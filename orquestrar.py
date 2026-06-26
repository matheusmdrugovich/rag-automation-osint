#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Orquestrador OSINT autônomo — Aftermarket Pesado (vault Drugovich).

Fluxo por CNPJ:
  ① FAN-OUT: 6 frentes do diamante pesquisadas em PARALELO (cada uma = 1 agente headless).
  ② SÍNTESE: 1 agente compõe a nota; o PYTHON grava em new/<Nome>.md (escopo mecânico).
  ③ GATE: validar_nota_osint.py --finalize (auto-fix + bloqueadores).
  ④ GAP-FILL: re-roda SÓ as frentes ligadas aos bloqueadores; re-sintetiza.
  ⑤ APROVADO: injeta rodapé de proveniência (Python) → --indexar → atualiza a fila.

Motor configurável (default claude; gemini plugável via GEMINI_API_KEY).
O AGENTE só pesquisa/redige e DEVOLVE TEXTO; quem grava arquivos é o Python.
"""
import os
import sys
import re
import json
import time
import argparse
import subprocess
import shutil
import urllib.request
import urllib.error
from pathlib import Path
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor

try:
    import openpyxl
    HAS_OPENPYXL = True
except ImportError:
    HAS_OPENPYXL = False

# ============================================================
# CONFIG
# ============================================================
DEFAULT_CONFIG = {
    "engine": "claude",            # motor primário (compat)
    "engines": ["claude"],         # ordem de FALLBACK: se um limita/falha, tenta o próximo (ex.: ["claude","gemini-api"])
    "gemini_api_model": "gemini-2.5-flash",  # modelo da API Gemini (motor 'gemini-api'); troque p/ -pro se precisar
    "gemini_api_grounding": True,  # liga o google_search (grounding web) quando a frente usa WebSearch/WebFetch
    "concurrency": 6,              # frentes simultâneas
    "max_rounds": 7,               # limite de rodadas por CNPJ (inclui rodadas de reforço)
    "front_budget_usd": 1.10,      # teto por frente (alto p/ frentes de busca não morrerem no meio)
    "synth_budget_usd": 1.00,      # teto por síntese
    "front_timeout_s": 360,
    "synth_timeout_s": 420,
    "front_tools": "WebSearch WebFetch",
    "synth_tools": "Read",
    "adversarial": True,           # gate editorial: verificar ✅ com busca antes de indexar
    "deep": False,                 # True = 1 cético por afirmação (custoso, todas)
    "skeptic_budget_usd": 0.80,
    "skeptic_timeout_s": 420,
    "max_claims": 25,              # teto de afirmações ✅ (modo --deep usa todas)
    "panel_max_claims": 10,        # painel (3 céticos) verifica as N de maior peso
    "editorial_min_verified": 0.90,  # % mínima de ✅ CONFIRMADAS independentemente p/ aprovar (piso editorial = 90)
    "e3_cache_unanimes": True,     # E3: cachear claims 3/3 confirmadas (texto idêntico) entre rodadas
    "e3_passe_final": True,        # E3: passe adversarial COMPLETO antes de aprovar (zero perda de qualidade)
    "gap_hunt_rounds": 1,          # rodada extra de "caça-lacuna" (1 passe; bounded p/ custo)
    "vision_enabled": True,        # frente de VISÃO condicional (lê logos do site)
    "vision_budget_usd": 0.70,
    "brand_clarity_min": 3,        # < N marcas confirmadas (ou 🔩 com lacuna) -> dispara visão
    "brand_canon_enabled": True,   # canonicalizar apelidos de marca antes do wikilink
}

# Marcadores de lacuna/desistência que disparam rodada de reforço (caça-lacuna)
GAP_RE = re.compile(
    r'n[ãa]o\s+(localizad[ao]s?|identificad[ao]s?|confirmad[ao]s?|encontrad[ao]s?|divulgad[ao]s?|'
    r'foi\s+poss[íi]vel\s+(localizar|identificar|confirmar|obter|apurar))\b'
    r'|\bdesconhecid[ao]s?\b|\b(a|por)\s+confirmar\b|\bsem\s+(dados|informa[çc][ãa]o|registro)\s+(p[úu]blic|encontrad|localizad)',
    re.IGNORECASE)

def detect_gaps(note_text):
    """Marcadores de desistência APENAS no corpo factual. EXCLUI a seção 🧾 Evidências/Lacunas
    (onde documentar lacuna é CORRETO) — senão a caça-lacuna dispara em toda nota bem-formada."""
    body = re.split(r'^##\s+🧾', note_text, maxsplit=1, flags=re.MULTILINE)[0]
    gaps = []
    for line in body.split('\n'):
        s = line.strip()
        if not s or s.startswith('#'):
            continue
        if GAP_RE.search(s):
            gaps.append(re.sub(r'^[\s\-\*>|]+', '', s)[:110])
    # dedup
    seen, out = set(), []
    for g in gaps:
        if g[:60] not in seen:
            seen.add(g[:60]); out.append(g)
    return out

# Lentes do painel cético (default: 3 votam; ✅ cai se >= 2 refutam)
LENSES = [
    ("cadastral", "razão social, CNPJ, sócios/QSA, fundação, natureza jurídica, filiais."),
    ("digital-comercial", "site, e-commerce, preços, catálogo, montadoras/marcas atendidas, redes."),
    ("mercado", "porte, faturamento, prêmios, posição competitiva, processos/reputação."),
]
ENGINE_LABEL = {"claude": "Claude", "gemini": "Gemini", "agy": "Antigravity", "antigravity": "Antigravity",
                "gemini-api": "Gemini API", "gemini_api": "Gemini API"}

def load_config(root, cli_overrides):
    cfg = dict(DEFAULT_CONFIG)
    cfgfile = root / "orquestrar_config.json"
    if cfgfile.exists():
        try:
            cfg.update(json.loads(cfgfile.read_text(encoding="utf-8")))
        except Exception as e:
            print(f"[aviso] orquestrar_config.json inválido ({e}); usando defaults.")
    for k, v in cli_overrides.items():
        if v is not None:
            cfg[k] = v
    return cfg

# ============================================================
# AS 6 FRENTES DO DIAMANTE (prompts de pesquisa)
# ============================================================
FRONTS = [
    ("F1", "Identificação, Razão Social e GRUPO ECONÔMICO",
     "Apure: razão social atual e anteriores, nome fantasia/aliases, natureza jurídica, "
     "data de fundação, QSA (sócios/administradores atuais e históricos), capital social. "
     "GRUPO ECONÔMICO (CRÍTICO): identifique se a empresa pertence a um grupo/holding e ENUMERE as "
     "empresas-irmãs/coligadas POR NOME — NÃO confie só na lista que o grupo publica no próprio site. "
     "Faça BOLA DE NEVE: para cada sócio/administrador controlador, busque as OUTRAS empresas dele "
     "(dorks: nome do sócio + 'autopeças'/setor + cidade; econodata/cnpj.info/casadosdados do sócio) e "
     "varra distribuidoras do MESMO setor na MESMA cidade ligadas à família — empresas-irmãs podem ter "
     "MARCA e CNPJ-RAIZ DIFERENTES (não só o nome do grupo). REGRA: se uma fonte disser 'sócio em N empresas' "
     "ou 'grupo de N empresas' e você listou MENOS, isso é GATILHO DE BUSCA (feche a lista), NÃO lacuna. "
     "Cada empresa-irmã confirmada vai com cidade-UF e CNPJ-raiz."),
    ("F2", "Mapeamento de CNPJs por raiz (CRÍTICO)",
     "Mapeie TODAS as inscrições da raiz do CNPJ: matriz + filiais (ativas E baixadas), com "
     "cidade-UF e endereço de cada unidade. Marque baixadas explicitamente."),
    ("F3", "Cobertura do site oficial, subdomínios, catálogo e PÁGINA INSTITUCIONAL",
     "LEIA OBRIGATORIAMENTE a página institucional/história do site — tente /quem-somos, /quem-somos, "
     "/sobre, /sobre-nos, /historia, /nossa-historia, /empresa, /institucional, /a-empresa — e EXTRAIA "
     "TODA marca nomeada na história em texto corrido (ex.: 'tornou-se revendedora autorizada de Bosch, "
     "Bridgestone e Firestone'; 'representante exclusiva da Bandag'): essas marcas contam como CONFIRMADAS. "
     "Depois vasculhe o restante do site E subdomínios de catálogo/vitrine/cotação (outlet*, *catalogo*, "
     "truckplace, vendaonline, loja*) e EXTRAIA a lista COMPLETA de MARCAS de fornecedores/peças (vitrine, "
     "filtros, departamentos, carrossel 'parceiros / nossos parceiros') e as MONTADORAS de caminhão "
     "atendidas — só as REALMENTE vistas (com URL/fonte), SEM deduzir. Verifique: e-commerce (checkout?), "
     "catálogo online, PREÇOS PÚBLICOS sem login, pedido/cotação online, marca própria, redes (URLs). "
     "VERIFICAÇÃO DE PROPRIEDADE (obrigatória): para QUALQUER domínio/site além do oficial principal, "
     "confirme que pertence ao MESMO CNPJ-alvo lendo rodapé/Contato/Quem-somos — deve bater CNPJ OU razão "
     "social OU cidade-UF do alvo. Se mostrar OUTRO CNPJ/cidade (ex.: outra UF), é HOMÔNIMO: NÃO atribua "
     "nada dele e reporte 'homônimo, descartado'. Nome parecido NÃO é prova. Liste unidades com cidade-UF."),
    ("F4", "Prêmios e certificações",
     "Apure certificações (ISO etc.), prêmios setoriais, associações e participações de classe."),
    ("F5", "Inteligência processual e reputacional",
     "Busque processos relevantes, ações PF/MPF/Receita/CARF, recuperação judicial, riscos "
     "reputacionais. Se nada for localizado, registre a ausência nos limites das buscas."),
    ("F6", "Triangulação multi-fonte e mercado",
     "Triangule porte, faturamento, nº de funcionários/frota, posição competitiva regional, "
     "e a RELAÇÃO com a [[Drugovich]] (concorrente/cliente/fornecedora/parceira) com justificativa."),
]

def front_prompt(empresa, cnpj, key, desc, instr, extra=""):
    extra_block = f"\n\nPRIORIDADE — dados específicos a localizar/confirmar (apontados por revisão):\n{extra}" if extra else ""
    return f"""Você é um pesquisador OSINT especializado no aftermarket de veículos comerciais
pesados (caminhões/ônibus) no Brasil. Pesquise SOMENTE a empresa-alvo abaixo.

EMPRESA-ALVO: {empresa}
CNPJ (dica): {cnpj}
FRENTE: {key} — {desc}

OBJETIVO DESTA FRENTE:
{instr}{extra_block}

REGRAS:
- Use web search; priorize fontes primárias (site oficial, Receita/JUCESP, editais, imprensa).
- IDENTIDADE (anti-homônimo): antes de atribuir QUALQUER CNPJ, site, filial, sócio ou marca ao alvo,
  confirme que **o nome bate de verdade E a cidade-UF bate**. "JC Diesel" ≠ "VS Diesel"; "Compeças" ≠
  "Compeças Multimarca"; cidade/UF diferente = empresa diferente. Nome só parecido NÃO é prova — se divergir,
  é HOMÔNIMO: descarte e diga "homônimo (não é o alvo)". Reporte a cidade-UF de tudo que atribuir.
- PERSISTÊNCIA OBRIGATÓRIA: antes de declarar QUALQUER dado como "não localizado", ESGOTE estas vias —
  (1) variações de query (razão social, nome fantasia, CNPJ, nomes de sócios); (2) agregadores
  (cnpj.biz, casadosdados, econodata, cnpjs.rocks); (3) Google dorks (`site:`, `filetype:pdf`, "termo exato");
  (4) LinkedIn / Instagram / Facebook / Reclame Aqui; (5) imprensa regional e diário oficial.
  Só registre lacuna APÓS esgotar, dizendo ONDE procurou. "Não encontrei" sem ter esgotado as vias é PROIBIDO.
- Responda em pt-BR, conciso e factual. Cada afirmação com a FONTE (URL) quando houver.
- Calibre confiança: ✅ confirmado | 🟡 plausível | ⚠️ hipótese | ❌ refutado.
- Use wikilinks [[...]] (positivos) para empresas, cidades [[Cidade-UF]], montadoras e marcas.
- NÃO escreva arquivos. Apenas DEVOLVA o texto dos achados desta frente."""

# ============================================================
# INVOCAÇÃO DO AGENTE (motor configurável; prompt grande via stdin)
# ============================================================
class LimitReached(Exception):
    """Limite de USO/quota do plano atingido — abortar o lote de forma retomável."""

def _is_usage_limit(s):
    """Limite real do plano (parar e retomar depois). NÃO inclui 529/overloaded (transitório)."""
    t = (s or "").lower()
    return any(k in t for k in (
        "usage limit", "limit reached", "quota", "credit balance", "out of credit",
        "insufficient credit", "exceeded your"))

def _is_transient(s):
    """Erro transitório de servidor/rate — vale RETRY com backoff."""
    t = (s or "").lower()
    return any(k in t for k in (
        "overloaded", "529", "503", "502", "500", "too many requests", "rate limit",
        "rate_limit", "429", "try again", "temporarily", "server-side", "timeout", "econnreset"))

def _engine_cmd(engine, trigger, tools, budget):
    """Comando do motor. (cmd, use_json).
    NOTA agy/Antigravity (v2.1.4): NÃO funciona headless no Windows. Três bloqueios:
      1) bug de não-TTY — `agy -p` descarta o stdout sob subprocess/pipe (saída vazia, exit 0);
         workaround oficial usa `script` (Linux/macOS), não há equivalente Windows;
      2) prompt só por argumento (não lê stdin) -> estoura o limite ~32k de linha de comando do Windows;
      3) runtime Electron pesado (sobe language_server + HTTPS local a cada chamada) -> inviável p/ fan-out.
    Por isso 'agy' é barrado em invoke_agent (gate agy_headless_ok). Flags abaixo já corrigidas
    (--dangerously-skip-permissions, --print, flags ANTES do prompt) p/ quando o bug de não-TTY for resolvido."""
    if engine == "claude":
        return (["claude", "-p", trigger, "--allowedTools", tools,
                 "--max-budget-usd", str(budget), "--output-format", "json"], True)
    if engine in ("agy", "antigravity"):
        return (["agy", "--dangerously-skip-permissions", "--print", trigger], False)
    if engine == "gemini":
        return (["gemini", "-y", "-p", trigger], False)   # requer GEMINI_API_KEY
    return (None, False)

# ------------------------------------------------------------
# Motor 'gemini-api' — chamada HTTP direta à API Gemini (sem CLI, sem TTY).
# Higiênico p/ automação: prompt grande sem limite de 32k, paralelizável, com grounding de busca.
# ------------------------------------------------------------
def _gemini_api_key():
    """Lê a key de forma SEGURA: env GEMINI_API_KEY (recomendado) ou arquivo local '.gemini_api_key'
    (na pasta de execução, 1 linha). NUNCA hardcode a key no código."""
    k = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    if k:
        return k
    for p in (Path.cwd() / ".gemini_api_key", Path.cwd() / "registros" / ".gemini_api_key"):
        try:
            if p.exists():
                return p.read_text(encoding="utf-8").strip()
        except Exception:
            pass
    return ""

def _invoke_gemini_api(cfg, full_prompt, tools, timeout):
    """Roda UM prompt na API Gemini (generateContent). Mesmo contrato de _invoke_one:
    retorna {ok,text,cost,error}; levanta LimitReached em cota/limite real."""
    key = _gemini_api_key()
    if not key:
        return {"ok": False, "text": "", "cost": 0.0,
                "error": "GEMINI_API_KEY ausente (defina a variável de ambiente ou crie .gemini_api_key)"}
    model = cfg.get("gemini_api_model", "gemini-2.5-flash")
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent")
    body = {"contents": [{"role": "user", "parts": [{"text": full_prompt}]}]}
    # grounding de busca quando a frente é de pesquisa (paralelo ao --allowedTools WebSearch do Claude)
    if cfg.get("gemini_api_grounding", True) and tools and ("WebSearch" in tools or "WebFetch" in tools):
        body["tools"] = [{"google_search": {}}]
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    backoff = [5, 12, 30]
    for attempt in range(4):
        req = urllib.request.Request(url, data=data, method="POST",
                                     headers={"Content-Type": "application/json", "x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            try:
                detail = e.read().decode("utf-8", "replace")
            except Exception:
                detail = ""
            combined = f"HTTP {e.code} {detail}"
            if e.code in (429,) or _is_usage_limit(combined) or "RESOURCE_EXHAUSTED" in detail or "quota" in detail.lower():
                raise LimitReached(combined.strip()[:200])
            if (e.code in (500, 502, 503, 504) or _is_transient(combined)) and attempt < 3:
                time.sleep(backoff[attempt]); continue
            return {"ok": False, "text": "", "cost": 0.0, "error": combined.strip()[:300]}
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < 3:
                time.sleep(backoff[attempt]); continue
            return {"ok": False, "text": "", "cost": 0.0, "error": f"rede: {str(e)[:200]}"}
        # extrai o texto da resposta
        try:
            cand = (payload.get("candidates") or [{}])[0]
            parts = (cand.get("content") or {}).get("parts") or []
            text = "".join(p.get("text", "") for p in parts).strip()
        except Exception:
            text = ""
        if not text:
            fb = payload.get("promptFeedback") or {}
            if attempt < 3 and not fb:
                time.sleep(backoff[attempt]); continue
            return {"ok": False, "text": "", "cost": 0.0,
                    "error": f"resposta vazia/bloqueada: {json.dumps(fb, ensure_ascii=False)[:200]}"}
        return {"ok": True, "text": text, "cost": 0.0, "error": None}   # API não retorna custo
    return {"ok": False, "text": "", "cost": 0.0, "error": "falhou após retries"}

def _invoke_one(cmd, use_json, full_prompt, timeout):
    """Roda UM motor com retry de erro transitório (529/rate). Levanta LimitReached em limite de uso real."""
    env = os.environ.copy(); env["PYTHONIOENCODING"] = "utf-8"
    backoff = [5, 12, 30]
    for attempt in range(4):
        try:
            p = subprocess.run(cmd, input=full_prompt, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=timeout, env=env)
        except subprocess.TimeoutExpired:
            if attempt < 3:
                time.sleep(backoff[attempt]); continue
            return {"ok": False, "text": "", "cost": 0.0, "error": "timeout"}
        except FileNotFoundError:
            return {"ok": False, "text": "", "cost": 0.0, "error": f"binário '{cmd[0]}' não encontrado no PATH"}
        out = p.stdout or ""
        data = {}
        if use_json and "{" in out:
            try:
                data = json.loads(out[out.find("{"):])
            except Exception:
                data = {}
        combined = (p.stderr or "") + " " + str(data.get("result", "")) + " " + (out if not data else "")
        cost = float(data.get("total_cost_usd", 0.0) or 0.0)
        failed = (p.returncode != 0) or bool(data.get("is_error"))
        if failed:
            if _is_usage_limit(combined):
                raise LimitReached(combined.strip()[:200])
            if _is_transient(combined) and attempt < 3:
                time.sleep(backoff[attempt]); continue
            return {"ok": False, "text": data.get("result", "") or out, "cost": cost, "error": combined.strip()[:300]}
        return {"ok": True, "text": data.get("result", out), "cost": cost, "error": None}
    return {"ok": False, "text": "", "cost": 0.0, "error": "falhou após retries (transitório)"}

def invoke_agent(cfg, full_prompt, tools, budget, timeout,
                 trigger="Execute a tarefa descrita no conteúdo recebido."):
    engines = cfg.get("engines") or [cfg.get("engine", "claude")]
    last = {"ok": False, "text": "", "cost": 0.0, "error": "sem motor"}
    limit_exc = None
    for idx, engine in enumerate(engines):
        # Gate agy/Antigravity: trava headless no Windows (bug de não-TTY + Electron). Falha NA HORA
        # com motivo claro, em vez de pendurar minutos em retries vazios. Reabilite com agy_headless_ok=True.
        if engine in ("agy", "antigravity") and not cfg.get("agy_headless_ok"):
            msg = ("motor 'agy' não roda headless no Windows nesta versão (bug de não-TTY do Antigravity CLI: "
                   "stdout descartado sob subprocess; prompt só por argumento; runtime Electron). Use --engine claude.")
            last = {"ok": False, "text": "", "cost": 0.0, "error": msg}
            if idx < len(engines) - 1:
                print(f"      [motor] 'agy' indisponível (headless) -> fallback p/ '{engines[idx+1]}'", flush=True); continue
            print(f"      [motor] {msg}", flush=True); continue
        # Motor 'gemini-api': chamada HTTP (não é subprocess de CLI).
        if engine in ("gemini-api", "gemini_api"):
            try:
                res = _invoke_gemini_api(cfg, full_prompt, tools, timeout)
            except LimitReached as e:
                limit_exc = e
                if idx < len(engines) - 1:
                    print(f"      [motor] '{engine}' atingiu limite -> fallback p/ '{engines[idx+1]}'", flush=True); continue
                raise
            if res["ok"]:
                return res
            last = res
            if idx < len(engines) - 1:
                print(f"      [motor] '{engine}' falhou ({res.get('error','')[:80]}) -> fallback p/ '{engines[idx+1]}'", flush=True)
            continue
        cmd, use_json = _engine_cmd(engine, trigger, tools, budget)
        if cmd is None:
            last = {"ok": False, "text": "", "cost": 0.0, "error": f"engine desconhecido: {engine}"}; continue
        try:
            res = _invoke_one(cmd, use_json, full_prompt, timeout)
        except LimitReached as e:
            limit_exc = e
            if idx < len(engines) - 1:
                print(f"      [motor] '{engine}' atingiu limite -> fallback p/ '{engines[idx+1]}'", flush=True)
                continue
            raise
        if res["ok"]:
            return res
        last = res
        if idx < len(engines) - 1:
            print(f"      [motor] '{engine}' falhou -> fallback p/ '{engines[idx+1]}'", flush=True)
    if limit_exc and not last.get("ok"):
        raise limit_exc
    return last

# ============================================================
# ① FAN-OUT  /  ② SÍNTESE
# ============================================================
def research_fronts(cfg, empresa, cnpj, cache_dir, only=None, extra=""):
    targets = [f for f in FRONTS if (only is None or f[0] in only)]

    print(f"    [fan-out] {len(targets)} frente(s) em paralelo: {', '.join(f[0] for f in targets)} ...", flush=True)

    def run_one(f):
        key, desc, instr = f
        prompt = front_prompt(empresa, cnpj, key, desc, instr, extra)
        res = invoke_agent(cfg, prompt, cfg["front_tools"], cfg["front_budget_usd"], cfg["front_timeout_s"])
        retried = False
        if not (res["ok"] and res["text"].strip()):
            # Retry 1x: falha transitória de uma frente não pode enfraquecer a nota.
            retried = True
            cost0 = res["cost"]
            res = invoke_agent(cfg, prompt, cfg["front_tools"], cfg["front_budget_usd"], cfg["front_timeout_s"])
            res["cost"] += cost0
        if res["text"].strip():
            (cache_dir / f"{key}.md").write_text(res["text"], encoding="utf-8")
        good = res["ok"] and res["text"].strip()
        status = ("ok" if good else f"FALHA({res.get('error')})") + (" [retry]" if retried else "")
        print(f"      [{key}] {status} | ${res['cost']:.2f}", flush=True)
        return key, res

    results = {}
    with ThreadPoolExecutor(max_workers=int(cfg["concurrency"])) as ex:
        for key, res in ex.map(run_one, targets):
            results[key] = res
    return results

def _strip_fence(t):
    t = t.strip()
    m = re.match(r'^```[a-zA-Z]*\s*\n(.*)\n```$', t, re.DOTALL)
    t = m.group(1).strip() if m else t
    # garantir que comece no YAML
    if not t.startswith('---'):
        i = t.find('\n---\n')
        if 0 <= i < 400:
            t = t[i+1:]
    return t

def synthesize(cfg, empresa, cnpj, cache_dir, note_path, fix_notes=None):
    findings = ""
    for key, desc, _ in FRONTS:
        p = cache_dir / f"{key}.md"
        if p.exists():
            findings += f"\n\n===== ACHADOS {key} — {desc} =====\n{p.read_text(encoding='utf-8')}"

    fix_block = ""
    if fix_notes:
        fix_block = ("\n\nRODADA DE REFORÇO — resolva ESPECIFICAMENTE estes pontos (use os ACHADOS atualizados acima):\n- "
                     + "\n- ".join(fix_notes)
                     + "\n\nPara DÚVIDAS, dubiedades, assunções sem certeza ou afirmações ✅ refutadas/não confirmadas:\n"
                       "  (a) traga a EVIDÊNCIA DECISIVA da nova rodada e mantenha ✅ apenas se houver fonte que confirme;\n"
                       "  (b) se as fontes CONFLITAM, apresente como DIVERGÊNCIA documentada (citar AMBAS as fontes) e use 🟡/⚠️;\n"
                       "  (c) se não houver confirmação, REBAIXE ✅→🟡 — NUNCA deixe uma ✅ sem fonte nem repita a afirmação não comprovada.")

    prompt = f"""Você é redator OSINT do vault Drugovich. Componha UMA nota no Padrão-Diamante v3.0
sobre a empresa abaixo, a partir dos ACHADOS das 6 frentes de pesquisa.

LEIA com a ferramenta Read o padrão exato antes de redigir:
- GEMINI.md
- prompt_padrao_diamante_v3_0.md

EMPRESA: {empresa}
CNPJ: {cnpj}

ADAPTE A ÊNFASE AO TIPO (campo `tipo` do YAML): autopeças → montadoras/marcas atendidas, e-commerce/catálogo/preços,
filiais; oficina → serviços/autorizações; concessionária → marca OEM + silo + rede; transportadora → frota/CNPJs/
corredores/certificações; frotista → ramo principal + frota; montadora → linhas/plantas/rede; fabricante → linhas de
produto/plantas/marca própria/origem; grupo de compra → associados/marcas negociadas/abrangência.

REQUISITOS OBRIGATÓRIOS (Padrão-Diamante v3.0):
- PRIMEIRA seção: "## 📋 Resumo executivo" (após o H1). A RELAÇÃO com a [[Drugovich]] vai AQUI (ou como
  inferência em §🧾) — NUNCA em seção/quadro próprio. PROIBIDO seção "Relação com a Drugovich", quadro
  comparativo empresa × Drugovich ou "Riscos para a Drugovich". Não presumir fornecimento sem fonte pública.
- YAML PURO: sem emojis/comentários; cnpj_raiz entre aspas.
- MONTADORAS de caminhão atendidas → `montadoras_relacionadas` em [[wikilink]] (todas as confirmadas).
- MARCAS de fornecedores/peças → `marcas_fornecedores_confirmadas` em [[wikilink]]: liste o MÁXIMO de marcas
  REAIS vistas no site/catálogo/vitrine/filtros/carrossel de parceiros (com fonte). É PROIBIDO listar marcas
  "plausíveis"/por dedução (NÃO use `marcas_fornecedores_plausiveis`). Sem confirmação → escreva "não localizadas".
  Marca citada por terceiro (agregador) só entra COM a fonte citada.
- "## 🏢 Unidades identificadas": UMA tabela ÚNICA (# | Cidade-UF | CNPJ | Endereço | Observação). NÃO subdividir em A/B/C.
- WIKILINKS somente em informação POSITIVA. NUNCA em negativa/ausência ("não trabalha com [[DAF]]", "[[Sincopeças]] ❌").
  Nesses casos use texto genérico SEM wikilink. NÃO documentar negativas verbosas ("≠", "não há menção a X").
- CIDADES: toda informação POSITIVA sobre cidade (presença física: matriz/filial, mesmo BAIXADA) vai como [[Cidade-UF]].
  Na tabela "Unidades identificadas", a coluna Cidade-UF é SEMPRE wikilink (a filial baixada ainda é presença física real;
  o status "baixada" fica na coluna Observação, não tira o wikilink da cidade).
- MARCA DECLARADA PELA PRÓPRIA EMPRESA (citada no site/catálogo/material dela como marca que trabalha/revende) =
  marca comercializada CONFIRMADA ✅ -> wikilink [[Marca]]. A declaração da própria empresa BASTA para tratá-la como
  marca que ela vende; NÃO rebaixar para 🟡 nem exigir fonte externa só para wikilinkar (a ressalva sobre "distribuição
  ativa/atual não triangulada", se houver, vai em texto separado, sem tirar o ✅/wikilink da marca).
- GRUPO ECONÔMICO: se houver grupo/holding, LISTE as empresas-irmãs/coligadas POR NOME em wikilink [[Empresa]] (com
  cidade-UF), incluindo as de MARCA/CNPJ-raiz DIFERENTE ligadas pelos mesmos sócios. Se a contagem declarada ("grupo de N
  empresas", "sócio em N empresas") NÃO bater com a lista nomeada, registre "lista de empresas do grupo possivelmente
  incompleta — N declaradas vs M nomeadas" em Pontos de atenção (não deixe a discrepância passar silenciosa).
- NÃO encerrar com lacuna do tipo "não extraído/verificado nesta rodada": se há dado relevante a buscar, traga-o.
- Flags quando apuradas: ecommerce, cotacao_online, precos_publicos, catalogo_online, marca_propria.
- `site_oficial` (https://) + subdomínios de catálogo/cotação achados; instagram/facebook/linkedin se houver.
- IDENTIDADE (anti-homônimo): só atribua CNPJ/site/filial/sócio/marca ao alvo se o NOME bater de verdade E a
  CIDADE-UF bater. "JC Diesel"≠"VS Diesel"; "X"≠"X Multimarca"; cidade/UF diferente = empresa diferente. Nome
  parecido NÃO é prova — divergiu, é HOMÔNIMO e NÃO entra (nem sites, nem marcas/montadoras inferidas dele).
- Incluir seções canônicas: 🏢 Estrutura Atual, 🏢 Unidades identificadas, 💻 Presença digital, ⚠️ Pontos de atenção, 🧾 Evidências consultadas e lacunas.
- Cautela SEMPRE numa ÚNICA seção "## ⚠️ Pontos de atenção" (NÃO criar "Conferir antes de promover"): além dos riscos,
  reúne os vínculos FRACOS p/ revisão humana ANTES de promover ao vault (domínio secundário não verificado, marca/montadora
  inferida ou 🟡, homônimo por perto, ✅ não confirmada, sócio/filial sem casamento nome+cidade), cada item com 🟡/⚠️. Se não
  houver fragilidade, "- Nenhum vínculo frágil identificado.". "## ⚠️ Divergências identificadas" é OPCIONAL e SÓ entra se houver
  conflito real de fonte (R16); se não houver divergência, OMITA-a (não deixe seção vazia).
- pt-BR ESTRITO. Tags ✅🔵🟡⚠️❌ só no corpo, nunca no YAML. NÃO inclua rodapé de proveniência nem "## 🔁 Mudanças vs. Rodada".{fix_block}

{findings}

Devolva APENAS o conteúdo .md completo da nota, começando na linha "---" do YAML. Não escreva arquivos."""

    res = invoke_agent(cfg, prompt, cfg["synth_tools"], cfg["synth_budget_usd"], cfg["synth_timeout_s"],
                       trigger="Componha a nota .md conforme as instruções recebidas; devolva só o markdown.")
    if res["text"].strip():
        note_path.write_text(_strip_fence(res["text"]), encoding="utf-8")
    return res

def revise_note(cfg, empresa, cnpj, cache_dir, note_path, fix_notes=None, base_text=None):
    """Etapa 1 — EDIÇÃO INCREMENTAL: corrige a nota EXISTENTE (patch), preservando o resto.
    Evita a regeneração total (que reintroduz problemas e perde conteúdo apurado)."""
    current = base_text if base_text is not None else (note_path.read_text(encoding="utf-8") if note_path.exists() else "")
    if not current.strip():
        return synthesize(cfg, empresa, cnpj, cache_dir, note_path, fix_notes=fix_notes)  # fallback: nada p/ revisar
    findings = ""
    for key, desc, _ in FRONTS:
        p = cache_dir / f"{key}.md"
        if p.exists():
            findings += f"\n\n===== ACHADOS {key} — {desc} =====\n{p.read_text(encoding='utf-8')}"
    pontos = ("\n- " + "\n- ".join(fix_notes)) if fix_notes else " (nenhum específico — revisar consistência geral)"

    prompt = f"""Você é EDITOR OSINT do vault Drugovich. Recebe uma NOTA EXISTENTE e deve REVISÁ-LA —
NÃO reescreva do zero. PRESERVE integralmente todo o conteúdo correto; altere APENAS o necessário
para resolver os pontos abaixo (e mantenha o Padrão-Diamante v3.0 e as regras já aplicadas na nota).

PONTOS A CORRIGIR (somente estes):{pontos}

Regras ao corrigir:
- Para ✅ REFUTADAS ou não confirmadas: traga a evidência decisiva; mantenha ✅ só com fonte; fontes em
  conflito → DIVERGÊNCIA documentada (ambas as fontes) em 🟡/⚠️; sem confirmação → REBAIXE ✅→🟡.
- WIKILINK só em informação positiva (nunca em negativa/ausência).
- PROPRIEDADE DE DOMÍNIO: site/entidade de nome parecido mas com outro CNPJ/cidade-UF é HOMÔNIMO — remova seus dados.
- NÃO crie seção/quadro de relação com a Drugovich; NÃO deixe "nesta rodada"; pt-BR estrito.

ACHADOS desta rodada (use para corrigir os pontos acima):
{findings}

NOTA ATUAL (preserve o resto; devolva-a INTEIRA já corrigida):
=====NOTA=====
{current}
=====FIM=====

Devolva APENAS o .md completo da nota corrigida, começando na linha "---" do YAML. Não escreva arquivos."""

    res = invoke_agent(cfg, prompt, cfg["synth_tools"], cfg["synth_budget_usd"], cfg["synth_timeout_s"],
                       trigger="Revise a nota conforme as instruções; devolva só o markdown completo corrigido.")
    if res["text"].strip():
        note_path.write_text(_strip_fence(res["text"]), encoding="utf-8")
    return res

# ============================================================
# ③ GATE  /  ⑤ INDEXAR  (delegam ao validar_nota_osint.py)
# ============================================================
def _run_validator(root, *extra):
    cmd = [sys.executable, str(root / "validar_nota_osint.py"), "--root", str(root), *extra]
    env = os.environ.copy(); env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env)

def run_finalize(root, note_path):
    p = _run_validator(root, "--finalize", str(note_path), "--json")
    try:
        data = json.loads(p.stdout[p.stdout.find("{"):])
    except Exception:
        data = {"verdict": "ERRO", "score_estrutural": 0,
                "bloqueadores": ["falha ao interpretar saída do --finalize"], "auto_fixes": []}
    data["_exit"] = p.returncode
    return data

def run_indexar(root, note_path):
    p = _run_validator(root, "--indexar", str(note_path))
    return p.stdout.strip()

# ============================================================
# FRENTE DE VISÃO (condicional) — lê logos do site quando marcas estão pouco claras
# ============================================================
def brand_clarity_low(note_text, min_brands):
    cnt = 0
    for key in ('montadoras_relacionadas', 'marcas_fornecedores_confirmadas'):
        m = re.search(r'^' + key + r':\s*(.*(?:\n[ \t]+-.*)*)', note_text, re.MULTILINE)
        if m:
            cnt += len(re.findall(r'\[\[', m.group(0)))
    sec = re.search(r'##\s+🔩.*?(?=^##\s|\Z)', note_text, re.DOTALL | re.MULTILINE)
    admite_lacuna = bool(sec and re.search(r'n[ãa]o\s+(localizad|identificad)', sec.group(0), re.IGNORECASE))
    return cnt < int(min_brands) or admite_lacuna

def _extract_site(note_text):
    m = re.search(r'^site_oficial:\s*(\S+)', note_text, re.MULTILINE)
    if m:
        return m.group(1).strip().strip('"').strip("'")
    m = re.search(r'https?://[^\s)\]\`"]+', note_text)
    return m.group(0) if m else None

def _download_images(urls, dest):
    import urllib.request
    dest.mkdir(parents=True, exist_ok=True)
    saved = []
    for i, u in enumerate(urls[:14]):
        try:
            ext = re.search(r'\.(png|jpe?g|webp|gif)', u, re.IGNORECASE)
            p = dest / f"logo_{i}{ext.group(0) if ext else '.jpg'}"
            req = urllib.request.Request(u, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = resp.read()
            if len(data) > 600:  # ignora vazios/spacer
                p.write_bytes(data); saved.append(p)
        except Exception:
            pass
    return saved

def vision_front(cfg, empresa, site_url, cache_dir):
    """Pega URLs de logos no site -> baixa -> identifica marcas por VISÃO. Retorna (marcas, custo)."""
    cost = 0.0
    # 1) URLs dos logos (agente com WebFetch)
    r1 = invoke_agent(cfg,
        f"""Acesse o site oficial de {empresa}: {site_url}
Liste as URLs COMPLETAS (https://) das IMAGENS de logos de marcas/parceiros/fornecedores
(carrossel 'parceiros / nossos parceiros', marcas em destaque). Apenas arquivos de imagem
(.png/.jpg/.jpeg/.webp). Responda APENAS JSON: {{"logos": ["url1","url2"]}} (máx 14).""",
        "WebFetch WebSearch", 0.30, 200, trigger="Liste as URLs dos logos em JSON.")
    cost += r1["cost"]
    urls = []
    try:
        urls = json.loads(r1["text"][r1["text"].find('{'):r1["text"].rfind('}') + 1]).get("logos", [])
    except Exception:
        pass
    if not urls:
        return [], cost, 0
    # 2) baixar
    files = _download_images(urls, cache_dir / "logos")
    if not files:
        return [], cost, 0
    # 3) identificar por visão (Read)
    listing = "\n".join(str(p.resolve()) for p in files)
    r2 = invoke_agent(cfg,
        f"""Há {len(files)} imagens de logos de marcas/parceiros de uma autopeças. LEIA cada arquivo
(ferramenta Read, caminhos absolutos abaixo) e identifique a MARCA/empresa de cada logo. Foque em
marcas de PEÇAS e MONTADORAS; ignore selos genéricos (conselhos, certificações, redes sociais).
Arquivos:
{listing}
Responda APENAS JSON: {{"marcas": ["Marca1","Marca2"]}} (só as legíveis e reais).""",
        "Read Glob", cfg.get("vision_budget_usd", 0.70), 300,
        trigger="Leia as imagens e devolva as marcas em JSON.")
    cost += r2["cost"]
    try:
        brands = json.loads(r2["text"][r2["text"].find('{'):r2["text"].rfind('}') + 1]).get("marcas", [])
    except Exception:
        brands = []
    return [b for b in brands if isinstance(b, str) and b.strip()], cost, len(files)

# ============================================================
# CANONICALIZAÇÃO DE MARCAS — resolve apelidos de mercado antes do wikilink
# (ex.: [[Rei Coxins]] -> [[Suporte Rei]]; [[Pistões KS]] -> [[KS Kolbenschmidt]])
# ============================================================
def extract_brand_wikilinks(note_text):
    targets = set()
    for key in ('montadoras_relacionadas', 'marcas_fornecedores_confirmadas',
                'marcas_fornecedores_plausiveis', 'marca_propria'):
        m = re.search(r'^' + key + r':\s*(.*(?:\n[ \t]+-.*)*)', note_text, re.MULTILINE)
        if m:
            targets.update(re.findall(r'\[\[([^\]|]+)\]\]', m.group(0)))
    sec = re.search(r'##\s+🔩.*?(?=^##\s|\Z)', note_text, re.DOTALL | re.MULTILINE)
    if sec:
        targets.update(re.findall(r'\[\[([^\]|]+)\]\]', sec.group(0)))
    return {t.strip() for t in targets if t.strip()}

def _aliases_path(root):
    p = root / "registros" / "marcas_aliases.json"
    return p if p.exists() else (root / "marcas_aliases.json")   # compat: aceita o local antigo

def load_homonimos(root):
    for p in (root / "registros" / "homonimos_empresas.json", root / "homonimos_empresas.json"):
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                return {}
    return {}

def homonimo_warning(root, empresa):
    """String de alerta com homônimos conhecidos da empresa (injetada nas frentes)."""
    reg = load_homonimos(root)
    ent = reg.get(empresa) or reg.get((empresa or "").strip())
    if not ent or not isinstance(ent, list):
        return ""
    homs = [e for e in ent if isinstance(e, dict) and e.get("papel") == "homonimo"]
    if not homs:
        return ""
    linhas = []
    for h in homs:
        desc = " / ".join(str(h.get(k)) for k in ("cnpj_raiz", "razao", "cidade_uf", "dominio") if h.get(k))
        linhas.append(f"  - {desc} — {h.get('nota','homônimo, NÃO confundir')}")
    return ("ATENÇÃO — HOMÔNIMOS CONHECIDOS desta empresa (NÃO atribuir dados deles ao alvo):\n"
            + "\n".join(linhas))

def load_aliases(root):
    p = _aliases_path(root)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}

def save_aliases(root, d):
    """Escrita ATÔMICA e à prova de encolhimento (um registro aprendido não pode ser zerado/truncado).
    - nunca persiste dict vazio;
    - se o arquivo atual tem MAIS entradas, mescla (preserva o que já existia);
    - grava em .tmp e faz os.replace -> um Ctrl+C no meio não deixa o arquivo em 0 byte."""
    if not d:
        return
    p = _aliases_path(root)
    try:
        if p.exists():
            cur = json.loads(p.read_text(encoding="utf-8") or "{}")
            if isinstance(cur, dict) and len(cur) > len(d):
                merged = dict(cur); merged.update(d); d = merged
    except Exception:
        pass
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, p)

def _canon_prompt(numbered):
    """Prompt de resolução de marca nova — segue registros/POLITICA_MARCAS.md (forma de MERCADO, não razão social)."""
    return f"""Estas são MENÇÕES de marcas de autopeças como aparecem em sites (podem ser APELIDOS de mercado).
Para CADA uma, devolva a forma de WIKILINK que o MERCADO DE AUTOPEÇAS usa para a MARCA DO PRODUTO.
REGRAS (política de marcas):
1. Marca de PRODUTO, nunca a holding/razão social. Ex.: lâmpada Philips = "Philips" (NÃO "Koninklijke Philips N.V.").
2. Marca específica e reconhecível -> forma CURTA. Ex.: "Autopoli", "Aspöck", "DAF", "Noma".
3. Sigla/nome AMBÍGUO -> forma longa que desambigua. Ex.: "IVA" -> "IVA Autopeças".
4. Colide com cidade/topônimo -> desambigua. Ex.: "Marília" -> "Indústria Marília".
5. Sigla pouco comum e já distintiva -> pode CURTA. Ex.: "AMS".
6. Apelido de balcão -> nome oficial conhecido. Ex.: "Pistões KS"/"KS" -> "KS Kolbenschmidt"; "Rei Coxins" -> "Suporte Rei".
Se NÃO existir como marca real, use "". NÃO invente e NÃO expanda para razão social.
{numbered}
Responda APENAS JSON: {{"1":"FormaCanonica","2":"..."}}"""

def canonicalize_brands(cfg, root, note_path):
    """Resolve apelidos de marca para o nome canônico. Dicionário (grátis) + LLM p/ novas (cacheia).
    Retorna (custo, {apelido: canonico} aplicados)."""
    text = note_path.read_text(encoding="utf-8")
    brands = extract_brand_wikilinks(text)
    if not brands:
        return 0.0, {}
    aliases = load_aliases(root)
    cost = 0.0
    unknown = sorted(b for b in brands if b not in aliases)
    if unknown:
        numbered = "\n".join(f"{i+1}. {b}" for i, b in enumerate(unknown))
        r = invoke_agent(cfg, _canon_prompt(numbered),
            "WebSearch WebFetch", cfg.get("vision_budget_usd", 0.70), 240,
            trigger="Verifique na web e responda só o JSON.")
        cost += r["cost"]
        added = 0
        if r.get("ok") and r.get("text"):       # só processa se o motor REALMENTE respondeu
            try:
                res = json.loads(r["text"][r["text"].find('{'):r["text"].rfind('}') + 1])
                for i, b in enumerate(unknown):
                    off = str(res.get(str(i + 1), "")).strip()
                    if off:
                        aliases[b] = off          # apelido -> canônico (ou identidade, cacheada)
                        added += 1
            except Exception:
                pass
        if added:                                # nunca regrava o registro se nada novo foi aprendido
            save_aliases(root, aliases)
    # Aplicar: substituir [[apelido]] -> [[canônico]] apenas quando difere
    applied = {}
    for b in brands:
        canon = aliases.get(b)
        if canon and canon != b:
            new = text.replace(f"[[{b}]]", f"[[{canon}]]")
            if new != text:
                text = new; applied[b] = canon
    if applied:
        note_path.write_text(text, encoding="utf-8")
    return cost, applied

# ============================================================
# ④ MAPA bloqueador -> frente(s) a re-pesquisar
# ============================================================
def blockers_to_fronts(blockers):
    fronts = set()
    for b in blockers:
        bl = b.lower()
        if "digital" in bl or "plataforma" in bl or "site" in bl or "marca" in bl or "fornecedor" in bl \
                or "cat[áa]logo" in bl or "catalogo" in bl or "pre[çc]o" in bl or "preco" in bl:
            fronts.add("F3")
        if "evid" in bl or "fontes" in bl or "funcion" in bl or "lacuna" in bl or "porte" in bl \
                or "faturamento" in bl or "headcount" in bl or "mercado" in bl:
            fronts.update(["F5", "F6"])
        if "cnpj" in bl or "estrutura" in bl or "unidades" in bl or "filia" in bl:
            fronts.add("F2")
        if "raz" in bl or "tipo" in bl or "yaml" in bl or "cnpj_raiz" in bl or "fund" in bl \
                or "s[óo]cio" in bl or "socio" in bl or "qsa" in bl or "capital" in bl or "natureza" in bl \
                or "grupo" in bl or "coligada" in bl or "holding" in bl or "irmã" in bl or "irma" in bl \
                or "relacionada" in bl:
            fronts.add("F1")
        if "processo" in bl or "reputac" in bl or "judicial" in bl or "receita" in bl:
            fronts.add("F5")
        # Bloco adversarial genérico (dúvida factual sem palavra-chave clara):
        # reforçar com cadastral + mercado, que cobrem a maioria.
        if "refutada" in bl or "verifica" in bl or "refor" in bl or "confirm" in bl:
            fronts.update(["F1", "F6"])
        # idioma EN / resumo / H1 / espaçamento -> só re-síntese (sem nova pesquisa)
    return fronts

# ============================================================
# RODAPÉ DE PROVENIÊNCIA (injetado pelo Python — round count fiel)
# ============================================================
FOOTER_RE = re.compile(r'\n*---\n_Nota gerada em .*?_\s*$', re.DOTALL)

def inject_footer(note_path, engine_label, rounds, date_str):
    t = FOOTER_RE.sub("", note_path.read_text(encoding="utf-8")).rstrip("\n")
    footer = f"\n\n---\n_Nota gerada em {date_str} via {engine_label} · {rounds} rodada(s) de busca._\n"
    note_path.write_text(t + footer, encoding="utf-8")

# ============================================================
# UTILIDADES
# ============================================================
def sanitize_filename(name):
    name = re.sub(r'[<>:"/\\|?*]', '', str(name)).strip()
    return name or "EMPRESA"

def log_event(root, event):
    d = root / ".osint_runtime" / "logs"
    d.mkdir(parents=True, exist_ok=True)
    event["ts"] = datetime.now().isoformat()
    with open(d / f"orq_{datetime.now().strftime('%Y%m%d')}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")

# ============================================================
# PARTE 1 — VERIFICAÇÃO ADVERSARIAL (gate editorial: refutar ✅)
# ============================================================
def extract_confirmed_claims(note_text, cap):
    claims, seen = [], set()
    for line in note_text.split('\n'):
        if '✅' in line:
            c = re.sub(r'^[\s\-\*>#|]+', '', line).replace('✅', '').strip(' |-*').strip()
            if len(c) > 12 and c[:80] not in seen:
                seen.add(c[:80]); claims.append(c)
    return claims[:cap]

def skeptic_prompt(empresa, cnpj, lens, lens_instr, claims):
    numbered = "\n".join(f"{i+1}. {c}" for i, c in enumerate(claims))
    return f"""Você é um AUDITOR CÉTICO (lente: {lens}) verificando afirmações de uma nota OSINT
sobre {empresa} (CNPJ {cnpj}). Foco da sua lente: {lens_instr}

MÉTODO OBRIGATÓRIO: para CADA afirmação, EXECUTE pelo menos uma BUSCA WEB independente
(site oficial, Receita/agregadores como cnpj.biz/casadosdados, imprensa) ANTES de julgar.
É PROIBIDO responder "inconclusivo" só por não ter buscado — busque primeiro.

Veredito por afirmação (com base no que VOCÊ encontrou na busca):
- "sustentado": achou fonte independente que CONFIRMA → cite a fonte/URL em "nota".
- "refutado": a evidência CONTRADIZ a afirmação → cite a fonte/URL.
- "inconclusivo": buscou e NÃO há fonte pública que confirme nem refute.

AFIRMAÇÕES A VERIFICAR:
{numbered}

Responda APENAS um JSON, uma chave por número:
{{"1":{{"v":"sustentado|refutado|inconclusivo","nota":"fonte/URL curta"}}, "2":{{...}}}}"""

def _parse_verdicts(text):
    try:
        return json.loads(text[text.find('{'):text.rfind('}') + 1])
    except Exception:
        return {}

def adversarial_review(cfg, empresa, cnpj, note_path, cache_confirmadas=None):
    note = note_path.read_text(encoding="utf-8")
    deep = cfg.get("deep")
    all_claims = extract_confirmed_claims(note, int(cfg["max_claims"]))
    if not all_claims:
        return {"verdict": "APROVADO", "total": 0, "verified": 0, "refuted": [], "inconclusive": 0,
                "score": 100, "cost": 0.0, "usou_cache": False, "novas_unanimes": set()}
    claims = all_claims if deep else all_claims[:int(cfg.get("panel_max_claims", 10))]

    # E3 (conservador): cache só em modo painel (não-deep); só claim UNÂNIME (3/3) e texto idêntico.
    cache = cache_confirmadas if (cache_confirmadas and not deep) else set()
    cacheadas = [c for c in claims if c in cache]
    verificar = [c for c in claims if c not in cache]
    usou_cache = bool(cacheadas)

    cost = 0.0
    sust = {i: 0 for i in range(len(verificar))}  # votos "sustentado"
    refu = {i: 0 for i in range(len(verificar))}  # votos "refutado"
    need = 1 if deep else 2                        # maioria do painel (3) = 2

    if verificar and deep:
        def judge(item):
            i, c = item
            r = invoke_agent(cfg, skeptic_prompt(empresa, cnpj, "foco único", "verifique esta única afirmação", [c]),
                             "WebSearch WebFetch", cfg["skeptic_budget_usd"], cfg["skeptic_timeout_s"],
                             trigger="Busque na web e responda só o JSON.")
            return i, str(_parse_verdicts(r["text"]).get("1", {}).get("v", "inconclusivo")).lower(), r["cost"]
        with ThreadPoolExecutor(max_workers=int(cfg["concurrency"])) as ex:
            for i, v, cc in ex.map(judge, list(enumerate(verificar))):
                cost += cc
                if v == "sustentado": sust[i] += 1
                elif v == "refutado": refu[i] += 1
    elif verificar:
        def run_lens(lens):
            r = invoke_agent(cfg, skeptic_prompt(empresa, cnpj, lens[0], lens[1], verificar),
                             "WebSearch WebFetch", cfg["skeptic_budget_usd"], cfg["skeptic_timeout_s"],
                             trigger="Busque na web e responda só o JSON.")
            return _parse_verdicts(r["text"]), r["cost"]
        with ThreadPoolExecutor(max_workers=3) as ex:
            for vd, cc in ex.map(run_lens, LENSES):
                cost += cc
                for i in range(len(verificar)):
                    v = str(vd.get(str(i + 1), {}).get("v", "")).lower()
                    if v == "sustentado": sust[i] += 1
                    elif v == "refutado": refu[i] += 1

    nv = len(verificar)
    refuted = [verificar[i] for i in range(nv) if refu[i] >= need]
    verified_idx = [i for i in range(nv) if sust[i] >= need and refu[i] < need]
    inconclusive_claims = [verificar[i] for i in range(nv) if i not in verified_idx and verificar[i] not in refuted]
    # E3: novas UNÂNIMES (3/3 em painel) entram no cache
    novas_unanimes = set() if deep else {verificar[i] for i in verified_idx if sust[i] >= 3}

    total = len(claims)
    verified = len(verified_idx) + len(cacheadas)   # cacheadas contam como verificadas
    inconclusive = len(inconclusive_claims)
    min_ver = float(cfg.get("editorial_min_verified", 0.40))
    aprovado = (len(refuted) == 0) and (verified >= min_ver * total)
    return {"verdict": "APROVADO" if aprovado else "BLOQUEADO", "total": total, "verified": verified,
            "refuted": refuted, "inconclusive": inconclusive, "inconclusive_claims": inconclusive_claims,
            "score": round(100 * verified / total), "cost": cost,
            "usou_cache": usou_cache, "novas_unanimes": novas_unanimes}

# ============================================================
# PARTE 2 — DETECÇÃO de colisão com nota do vault que tenha dado humano
# ============================================================
VAULT_DIRS = ["Autopeças", "Distribuidores de Peças", "Concessionários", "Oficinas", "Transportadoras",
              "Associações", "Fabricantes", "Postos", "Pessoas", "Cerealistas", "Montadoras", "Implementos",
              "Empresas diversas com frota", "Combustíveis", "Cooperativas Agroindustriais",
              "Cooperativas de Transporte"]
HUMAN_MARKERS = re.compile(r'!\[\[|[Pp]rimeiro contato|ligação de \[\[|##\s*🤝|[Cc]ontato passado')

def detect_vault_collision(root, note_path):
    name = note_path.name
    for d in VAULT_DIRS:
        base = root / d
        if not base.exists():
            continue
        for cand in base.rglob(name):
            try:
                if HUMAN_MARKERS.search(cand.read_text(encoding="utf-8", errors="replace")):
                    return str(cand.relative_to(root)).replace("\\", "/")
            except Exception:
                pass
    return None

# ============================================================
# PROCESSAMENTO DE UM CNPJ (o loop completo)
# ============================================================
def valida_cnpj(cnpj):  # mantido em sincronia com validar_nota_osint.valida_cnpj (E1)
    n = re.sub(r'\D', '', str(cnpj or ''))
    if len(n) != 14 or n == n[0] * 14:
        return False
    def _dv(base, pesos):
        r = sum(int(d) * p for d, p in zip(base, pesos)) % 11
        return '0' if r < 2 else str(11 - r)
    d1 = _dv(n[:12], [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    d2 = _dv(n[:12] + d1, [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    return n[12:] == d1 + d2

def process_cnpj(cfg, root, cnpj, nome_hint, dry_run=False):
    empresa = (nome_hint or cnpj or "").strip()
    note_path = root / "new" / (sanitize_filename(empresa) + ".md")
    # E1: CNPJ inválido (dígitos verificadores) -> não desperdiça 6 frentes
    if cnpj and re.search(r'\d', cnpj) and not valida_cnpj(cnpj):
        print(f"  [cnpj] '{cnpj}' inválido (dígitos verificadores) — não processado.", flush=True)
        return {"status": "cnpj_invalido", "note": str(note_path), "rounds": 0,
                "score": None, "editorial_score": None, "cost": 0.0,
                "blockers": ["CNPJ inválido (dígitos verificadores)"]}
    cache_dir = root / ".osint_runtime" / "cache" / (re.sub(r'\D', '', cnpj or '') or sanitize_filename(empresa))
    cache_dir.mkdir(parents=True, exist_ok=True)
    label = ENGINE_LABEL.get(cfg["engine"], cfg["engine"])

    if dry_run:
        max_r1 = 6 * cfg["front_budget_usd"] + cfg["synth_budget_usd"]
        print(f"  [DRY-RUN] {empresa} ({cnpj})")
        print(f"    motor={label} | concorrência={cfg['concurrency']} | max_rounds={cfg['max_rounds']}")
        print(f"    rodada 1: 6 frentes (cap ${cfg['front_budget_usd']:.2f} cada) + síntese "
              f"(cap ${cfg['synth_budget_usd']:.2f}) = teto ${max_r1:.2f}")
        print(f"    nota -> {note_path}")
        print(f"    exemplo de prompt da F3:\n      " +
              front_prompt(empresa, cnpj, *FRONTS[2][:1], FRONTS[2][1], FRONTS[2][2]).split(chr(10))[5][:90] + "...")
        return {"status": "dry_run", "rounds": 0, "cost": 0.0, "note": str(note_path)}

    # Correções dirigidas por revisão (correcoes.json keyed por CNPJ-dígitos)
    correcoes = ""
    corr_file = root / "correcoes.json"
    if corr_file.exists():
        try:
            data = json.loads(corr_file.read_text(encoding="utf-8"))
            val = data.get(re.sub(r'\D', '', cnpj or ''))
            if val:
                correcoes = val if isinstance(val, str) else "\n".join(val)
        except Exception:
            pass
    # Etapa 2: alerta de homônimos conhecidos -> prepend nas frentes
    _homo = homonimo_warning(root, empresa)
    if _homo:
        correcoes = (_homo + "\n\n" + correcoes).strip()

    total_cost = 0.0
    custos = {"frentes": 0.0, "sintese": 0.0, "canon": 0.0, "visao": 0.0, "adversarial": 0.0}  # E0: custo por estágio
    last_blockers = []
    gap_hunts = 0
    vision_tried = False
    editorial_pass_done = False
    confirmadas_unanimes = set()   # E3: claims 3/3 já confirmadas (texto idêntico) — não re-verificar
    for rnd in range(1, int(cfg["max_rounds"]) + 1):
        if rnd == 1:
            res = research_fronts(cfg, empresa, cnpj, cache_dir, extra=correcoes)
            _fc = sum(r["cost"] for r in res.values()); total_cost += _fc; custos["frentes"] += _fc
        else:
            gaps = blockers_to_fronts(last_blockers)
            if gaps:
                res = research_fronts(cfg, empresa, cnpj, cache_dir, only=gaps, extra=correcoes)
                _fc = sum(r["cost"] for r in res.values()); total_cost += _fc; custos["frentes"] += _fc

        rnd1_notes = [correcoes] if (rnd == 1 and correcoes) else None
        fn = last_blockers if rnd > 1 else rnd1_notes
        # Etapa 1: rodada 1 = compõe do zero; rodadas de reforço = EDIÇÃO INCREMENTAL (patch, preserva o resto)
        base_snapshot = note_path.read_text(encoding="utf-8") if (rnd > 1 and note_path.exists()) else None
        def _compose():
            if rnd == 1:
                return synthesize(cfg, empresa, cnpj, cache_dir, note_path, fix_notes=fn)
            return revise_note(cfg, empresa, cnpj, cache_dir, note_path, fix_notes=fn, base_text=base_snapshot)
        sres = _compose()
        total_cost += sres["cost"]; custos["sintese"] += sres["cost"]
        nt = note_path.read_text(encoding="utf-8") if note_path.exists() else ""
        if not nt.strip().startswith('---') or len(nt.strip()) < 800:
            # Saída quebrada (sem YAML / curta demais): restaura base boa e retry 1x.
            print("      [síntese] saída quebrada/curta — retry", flush=True)
            if base_snapshot is not None:
                note_path.write_text(base_snapshot, encoding="utf-8")
            sres = _compose()
            total_cost += sres["cost"]; custos["sintese"] += sres["cost"]
            nt = note_path.read_text(encoding="utf-8") if note_path.exists() else ""

        if not nt.strip().startswith('---'):
            log_event(root, {"empresa": empresa, "cnpj": cnpj, "rodada": rnd,
                             "evento": "sintese_quebrada", "erro": sres.get("error")})
            last_blockers = ["síntese não produziu nota válida (YAML ausente)"]
            continue

        # Inteligência de VISÃO: marcas pouco claras pelos meios de texto -> ler os logos do site
        if cfg.get("vision_enabled", True) and not vision_tried and brand_clarity_low(nt, cfg.get("brand_clarity_min", 3)):
            vision_tried = True
            site = _extract_site(nt)
            if site:
                vbrands, vcost, nimg = vision_front(cfg, empresa, site, cache_dir)
                total_cost += vcost; custos["visao"] += vcost
                print(f"      [visão] clareza de marcas baixa -> {nimg} logo(s) lido(s) | marcas: {vbrands} | ${vcost:.2f}", flush=True)
                log_event(root, {"empresa": empresa, "cnpj": cnpj, "rodada": rnd, "evento": "visao",
                                 "marcas_visao": vbrands, "logos": nimg})
                if vbrands:
                    last_blockers = ["Marcas CONFIRMADAS por leitura VISUAL dos logos do site oficial "
                                     "(incluir como confirmadas em marcas_fornecedores_confirmadas/montadoras, "
                                     "fonte 'logo no site oficial'): " + ", ".join(vbrands)]
                    continue  # re-síntese incorporando as marcas vistas nos logos

        # Canonicalizar apelidos de marca antes de validar/indexar (apelido de mercado -> nome oficial)
        if cfg.get("brand_canon_enabled", True):
            ccost, capplied = canonicalize_brands(cfg, root, note_path)
            total_cost += ccost; custos["canon"] += ccost
            if capplied:
                print(f"      [marcas] canonicalizado: {capplied} | ${ccost:.2f}", flush=True)
                log_event(root, {"empresa": empresa, "cnpj": cnpj, "rodada": rnd,
                                 "evento": "canon_marcas", "aplicado": capplied})

        gate = run_finalize(root, note_path)
        log_event(root, {"empresa": empresa, "cnpj": cnpj, "rodada": rnd,
                         "verdict": gate["verdict"], "score": gate.get("score_estrutural"),
                         "bloqueadores": gate.get("bloqueadores", []), "custo_acum": round(total_cost, 4)})
        print(f"    rodada {rnd}: {gate['verdict']} | score {gate.get('score_estrutural')} | "
              f"custo acum ${total_cost:.2f}")

        if gate["verdict"] == "APROVADO":
            # --- Gate editorial: verificação adversarial das afirmações ✅ ---
            edit_score = None
            if cfg.get("adversarial", True):
                _cache = confirmadas_unanimes if cfg.get("e3_cache_unanimes", True) else None
                adv = adversarial_review(cfg, empresa, cnpj, note_path, cache_confirmadas=_cache)
                confirmadas_unanimes |= adv["novas_unanimes"]
                # E3: ZERO-LOSS — se vai APROVAR usando cache, refaz painel COMPLETO antes de decidir
                if (cfg.get("e3_passe_final", True) and adv.get("usou_cache")
                        and not adv["refuted"] and not (adv["inconclusive"] and not editorial_pass_done)):
                    print("      [adversarial] passe final COMPLETO (zero-loss) — re-verificando tudo", flush=True)
                    adv = adversarial_review(cfg, empresa, cnpj, note_path, cache_confirmadas=None)
                    confirmadas_unanimes |= adv["novas_unanimes"]
                total_cost += adv["cost"]; custos["adversarial"] += adv["cost"]
                edit_score = adv["score"]
                print(f"      [adversarial] confirmadas {adv['verified']}/{adv['total']} "
                      f"| refutadas {len(adv['refuted'])} | inconclusivas {adv['inconclusive']} | ${adv['cost']:.2f}", flush=True)
                log_event(root, {"empresa": empresa, "cnpj": cnpj, "rodada": rnd, "evento": "adversarial",
                                 "verificadas": adv["verified"], "total": adv["total"],
                                 "refutadas": adv["refuted"], "inconclusivas": adv["inconclusive"],
                                 "inconclusivas_claims": adv.get("inconclusive_claims", [])[:10]})
                # Gate editorial SEMÂNTICO: refutada = corrige (sempre); inconclusiva = 1 passe de rebaixamento->🟡.
                if adv["refuted"]:
                    last_blockers = [f"Afirmação ✅ REFUTADA (contradição) — corrigir ou remover: {c}" for c in adv["refuted"]]
                    continue
                if adv["inconclusive"] and not editorial_pass_done:
                    editorial_pass_done = True
                    last_blockers = ["Afirmações ✅ NÃO confirmadas por fonte externa independente — para CADA uma: ache "
                                     "fonte que confirme OU rebaixe ✅→🟡 (nunca deixe ✅ sem fonte):\n   - "
                                     + "\n   - ".join(adv.get("inconclusive_claims", [])[:8])]
                    continue
                # zero refutadas + inconclusivas já tratadas -> APROVADO editorialmente

            # --- Caça-lacuna: mesmo aprovado, se há dados em lacuna e ainda há orçamento, reforçar ---
            gaps = detect_gaps(note_path.read_text(encoding="utf-8"))
            if gaps and gap_hunts < int(cfg.get("gap_hunt_rounds", 0)) and rnd < int(cfg["max_rounds"]):
                gap_hunts += 1
                print(f"      [caça-lacuna {gap_hunts}] {len(gaps)} lacuna(s) — rodada de reforço para esgotar a busca", flush=True)
                log_event(root, {"empresa": empresa, "cnpj": cnpj, "rodada": rnd, "evento": "gap_hunt", "lacunas": gaps[:10]})
                last_blockers = [f"Dado ainda em lacuna — ESGOTAR a busca (agregadores, dorks, redes, imprensa regional) antes de aceitar: {g}"
                                 for g in gaps[:8]]
                continue

            # --- Aprovado nos dois gates: rodapé + colisão de vault + indexar ---
            inject_footer(note_path, label, rnd, datetime.now().strftime("%d/%m/%y %H:%M:%S"))
            collision = detect_vault_collision(root, note_path)
            idx = run_indexar(root, note_path)
            print(f"    [custos] frentes ${custos['frentes']:.2f} · síntese ${custos['sintese']:.2f} · "
                  f"adversarial ${custos['adversarial']:.2f} · canon ${custos['canon']:.2f} · "
                  f"visão ${custos['visao']:.2f}", flush=True)
            obs_extra = ""
            if collision:
                obs_extra = f" | ⚠️ vault tem dado humano em '{collision}' — FAZER MERGE, não sobrescrever"
            return {"status": "indexado", "score": gate.get("score_estrutural"),
                    "editorial_score": edit_score, "rounds": rnd, "cost": total_cost, "custos": custos,
                    "note": str(note_path), "indexar": idx, "collision": collision, "obs_extra": obs_extra}
        last_blockers = gate.get("bloqueadores", [])

    return {"status": "travado", "rounds": int(cfg["max_rounds"]), "cost": total_cost, "custos": custos,
            "note": str(note_path), "blockers": last_blockers}

# ============================================================
# FILA (fila_cnpjs.xlsx)
# ============================================================
QCOL = {"cnpj": 1, "nome_hint": 2, "situacao": 3, "nota": 4, "arquivo_nota": 5, "data": 6, "observacao": 7}

def _backup(path):
    if path.exists():
        bdir = Path(__file__).resolve().parent / ".osint_runtime" / "backups"
        bdir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, bdir / f"{path.name}.bak_{datetime.now().strftime('%Y%m%d_%H%M%S')}")

def iter_queue(xlsx_path, situacoes):
    wb = openpyxl.load_workbook(xlsx_path)
    ws = wb.active
    rows = []
    for r in range(2, ws.max_row + 1):
        sit = ws.cell(r, QCOL["situacao"]).value
        cnpj = ws.cell(r, QCOL["cnpj"]).value
        if cnpj and sit in situacoes:
            rows.append((r, str(cnpj), ws.cell(r, QCOL["nome_hint"]).value))
    wb.close()
    return rows

def update_queue(xlsx_path, row_idx, situacao=None, nota=None, arquivo=None, obs=None):
    _backup(xlsx_path)
    wb = openpyxl.load_workbook(xlsx_path)
    ws = wb.active
    if situacao is not None: ws.cell(row_idx, QCOL["situacao"]).value = situacao
    if nota is not None: ws.cell(row_idx, QCOL["nota"]).value = nota
    if arquivo is not None: ws.cell(row_idx, QCOL["arquivo_nota"]).value = arquivo
    ws.cell(row_idx, QCOL["data"]).value = datetime.now().strftime("%Y-%m-%d")
    if obs is not None: ws.cell(row_idx, QCOL["observacao"]).value = obs
    wb.save(xlsx_path)
    wb.close()

# ============================================================
# MAIN
# ============================================================
def main():
    ap = argparse.ArgumentParser(description="Orquestrador OSINT autônomo (fan-out + gate)")
    ap.add_argument("--root", help="Raiz do projeto (default: cwd)")
    ap.add_argument("--once", help="Processar 1 alvo: CNPJ ou nome (não precisa estar na fila)")
    ap.add_argument("--hint", help="Nome da empresa (usado com --once quando se passa só o CNPJ)")
    ap.add_argument("--dry-run", action="store_true", help="Mostra prompts/custo-teto sem chamar o motor")
    ap.add_argument("--engine", choices=["claude", "gemini", "gemini-api", "agy", "antigravity"], help="Motor de pesquisa")
    ap.add_argument("--gemini-model", help="Modelo da API Gemini (ex.: gemini-2.5-flash, gemini-2.5-pro)")
    ap.add_argument("--max-rounds", type=int, help="Limite de rodadas por CNPJ")
    ap.add_argument("--limit", type=int, help="Máx. de CNPJs a processar da fila")
    ap.add_argument("--fila", default="fila_cnpjs.xlsx", help="Arquivo da fila")
    ap.add_argument("--deep", action="store_true", help="Adversarial: 1 cético por afirmação ✅ (custoso)")
    ap.add_argument("--no-adversarial", action="store_true", help="Pular a verificação adversarial")
    ap.add_argument("--no-sync", action="store_true", help="Não sincronizar a fila (novo→em_andamento) no início")
    ap.add_argument("--done-status", default="indexado", help="Status gravado na fila ao concluir (default: indexado; ex.: refeito)")
    args = ap.parse_args()

    root = Path(args.root).resolve() if args.root else Path(os.getcwd()).resolve()
    cfg = load_config(root, {"engine": args.engine, "max_rounds": args.max_rounds,
                             "deep": True if args.deep else None,
                             "adversarial": False if args.no_adversarial else None})
    if args.engine:
        cfg["engines"] = [args.engine]   # --engine força o motor (sem fallback)
    if args.gemini_model:
        cfg["gemini_api_model"] = args.gemini_model
    label = ENGINE_LABEL.get(cfg["engine"], cfg["engine"])
    print(f"== Orquestrador OSINT | motor={label} | raiz={root} ==")

    # ---- Modo --once ----
    if args.once:
        cnpj = args.once if re.search(r'\d', args.once) else ""
        nome = args.hint or (args.once if not cnpj else args.once)
        print(f"[once] alvo: {nome or cnpj} ({cnpj})")
        r = process_cnpj(cfg, root, cnpj, nome, dry_run=args.dry_run)
        print(f"\nRESULTADO: {r['status']} | rodadas={r.get('rounds')} | "
              f"score_estrutural={r.get('score')} | score_editorial={r.get('editorial_score')} | "
              f"custo=${r.get('cost',0):.2f}")
        if r.get('collision'):
            print(f"⚠️ MERGE: vault tem dado humano em '{r['collision']}' — não sobrescrever ao promover.")
        if r['status'] == 'travado':
            print("Bloqueadores finais:", r.get('blockers'))
        return

    # ---- Modo fila ----
    if not HAS_OPENPYXL:
        print("ERRO: openpyxl necessário para o modo fila. pip install openpyxl"); sys.exit(1)
    xlsx = root / args.fila
    if not xlsx.exists():
        print(f"ERRO: fila não encontrada: {xlsx}"); sys.exit(1)

    # Fail-fast: fila travada (aberta no Excel) impediria gravar status no meio do run.
    if not args.dry_run:
        try:
            with open(xlsx, 'r+b'):
                pass
        except PermissionError:
            print(f"ERRO: '{xlsx.name}' está travado (aberto no Excel?). FECHE o arquivo e rode de novo."); sys.exit(1)

    if args.dry_run:
        pend = iter_queue(xlsx, {"em_andamento", "novo"})   # preview inclui 'novo' sem mutar a fila
    else:
        if not args.no_sync:
            print("Sincronizando fila (novo → em_andamento / ja_existia)...")
            sp = _run_validator(root, "--fila", str(xlsx))
            print("  " + (sp.stdout or "").strip())
        pend = iter_queue(xlsx, {"em_andamento"})
    if args.limit:
        pend = pend[:args.limit]
    if not pend:
        print("Fila sem itens a processar. Marque CNPJs como 'novo' na fila e rode de novo.")
        return

    print(f"{len(pend)} CNPJ(s) em_andamento a processar.\n")
    results = []
    for i, (row_idx, cnpj, nome) in enumerate(pend):
        print(f"--- {nome or cnpj} ({cnpj}) ---")
        try:
            r = process_cnpj(cfg, root, cnpj, nome, dry_run=args.dry_run)
        except LimitReached as e:
            restantes = len(pend) - i
            print(f"\n⛔ LIMITE DE USO atingido durante '{nome or cnpj}'. Detalhe: {e}")
            print(f"   '{nome or cnpj}' permanece 'em_andamento' (retomável). Restam {restantes} nota(s) na fila.")
            print(f"   Retome quando o uso renovar: python orquestrar.py --done-status {args.done_status}")
            log_event(root, {"empresa": nome, "cnpj": cnpj, "evento": "limite_uso", "restantes": restantes})
            results.append({"nome": nome or cnpj, "status": "LIMITE", "rounds": None, "editorial": None, "cost": None})
            break
        except Exception as e:
            log_event(root, {"empresa": nome, "cnpj": cnpj, "evento": "erro_fatal", "erro": str(e)})
            if not args.dry_run:
                update_queue(xlsx, row_idx, situacao="erro", obs=f"Erro: {str(e)[:200]}")
            results.append({"nome": nome or cnpj, "status": "erro", "rounds": None, "editorial": None, "cost": None}); continue

        if args.dry_run:
            results.append({"nome": nome or cnpj, "status": "dry_run", "rounds": 0, "editorial": None, "cost": 0}); continue

        if r["status"] == "indexado":
            update_queue(xlsx, row_idx, situacao=args.done_status,
                         nota=r.get("editorial_score") or r.get("score"),
                         arquivo=r["note"].replace(str(root) + os.sep, "").replace("\\", "/"),
                         obs=f"{r['rounds']} rodada(s) via {label}; editorial {r.get('editorial_score')}/100"
                             + r.get("obs_extra", ""))
        elif r["status"] == "travado":
            update_queue(xlsx, row_idx, situacao="travado",
                         arquivo=r["note"].replace(str(root) + os.sep, "").replace("\\", "/"),
                         obs="Bloqueadores: " + "; ".join(r.get("blockers", []))[:250])
        elif r["status"] == "cnpj_invalido":
            update_queue(xlsx, row_idx, situacao="erro", obs="CNPJ inválido (dígitos verificadores)")
        results.append({"nome": nome or cnpj, "status": args.done_status if r["status"] == "indexado" else r["status"],
                        "rounds": r.get("rounds"), "editorial": r.get("editorial_score"), "cost": r.get("cost"),
                        "custos": r.get("custos"), "collision": r.get("collision")})

    _print_and_save_report(root, results, label)

def _print_and_save_report(root, results, label):
    total = sum(x["cost"] for x in results if x.get("cost"))
    lines = ["===== RESUMO DA EXECUÇÃO =====",
             f"{'Status':<12}{'Rod':<5}{'Edit':<6}{'Custo':<9}Nota"]
    for x in results:
        c = f"${x['cost']:.2f}" if x.get("cost") is not None else "-"
        ed = f"{x['editorial']}" if x.get("editorial") is not None else "-"
        rd = f"{x['rounds']}" if x.get("rounds") is not None else "-"
        flag = "  ⚠️MERGE" if x.get("collision") else ""
        lines.append(f"{x['status']:<12}{rd:<5}{ed:<6}{c:<9}{x['nome']}{flag}")
    lines.append(f"\nTotal: {len(results)} nota(s) | custo ${total:.2f}"
                 + (f" | média ${total/max(1,sum(1 for x in results if x.get('cost'))):.2f}" if total else ""))
    # E0: custo por estágio (agregado)
    agg = {"frentes": 0.0, "sintese": 0.0, "adversarial": 0.0, "canon": 0.0, "visao": 0.0}
    for x in results:
        for k in agg:
            agg[k] += (x.get("custos") or {}).get(k, 0.0)
    soma = sum(agg.values())
    if soma > 0:
        lines.append("Custo por estágio: " + " · ".join(
            f"{k} ${agg[k]:.2f} ({100*agg[k]/soma:.0f}%)" for k in
            sorted(agg, key=lambda k: -agg[k])))
    report = "\n".join(lines)
    print("\n" + report)
    try:
        d = root / ".osint_runtime" / "reports"; d.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        (d / f"run_{ts}.md").write_text(f"# Run {ts} (motor {label})\n\n```\n{report}\n```\n", encoding="utf-8")
        print(f"\n(relatório salvo em .osint_runtime/reports/run_{ts}.md)")
    except Exception:
        pass

if __name__ == "__main__":
    main()
