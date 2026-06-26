#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Mini-suite de regressão (determinística, SEM LLM/custo). Roda: python testes.py
Trava os bugs que já mordemos: loops de gate, 529, homônimo, wikilink negativo, etc."""
import sys, io, importlib.util
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parent

def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m

v = _load("v", "validar_nota_osint.py")
o = _load("o", "orquestrar.py")

PASS, FAIL = 0, 0
def check(cond, label):
    global PASS, FAIL
    if cond: PASS += 1; print(f"  ok  {label}")
    else: FAIL += 1; print(f"  XX  FALHOU: {label}")

# ---- normalize_note (auto-fixes que evitam loops) ----
note = '''---
tipo: autopecas
empresa: Teste
funcionarios: 0
---
# Teste
## 📋 Resumo executivo
Atua com [[Scania]].
## 💻 Presença digital
- Faturamento não verificado nesta rodada.
- Filiação à [[Sincopeças]] não consta ❌ — coerente.
'''
yd = v.parse_yaml(v.extract_frontmatter(note)[0])
out, fixes = v.normalize_note(note, yd)
check('funcionarios: 0' not in out, "normalize: omite funcionarios:0")
check('nesta rodada' not in out, "normalize: remove 'nesta rodada'")
check('[[Sincopeças]]' not in out and 'Sincopeças' in out, "normalize: tira wikilink negativo, mantém texto")
check('[[Scania]]' in out, "normalize: preserva wikilink positivo")

# ---- validate_quality_rules (R22 Drugovich, R4 negativo) ----
b, _ = v.validate_quality_rules("## Relação com a [[Drugovich]]\ntexto")
check(any('Drugovich' in x for x in b), "R22: bloqueia seção dedicada à Drugovich")
b2, _ = v.validate_quality_rules("- não trabalha com [[DAF]] aqui")
check(any('negativa' in x for x in b2), "R4: detecta wikilink negativo")
b3, _ = v.validate_quality_rules("- trabalha com [[DAF]] e [[Scania]]")
check(not b3, "R4: NÃO marca wikilink positivo (sem falso positivo)")

# ---- idioma EN ----
bl, _ = v.validate_language("Plataforma digital and catálogo de peças")
check(bool(bl), "idioma: detecta ' and ' (EN)")
bl2, _ = v.validate_language("modelo buy-and-build de private equity")
check(not bl2, "idioma: ignora 'buy-and-build' (hifenizado)")

# ---- índice: filtro por raiz-alvo (anti-homônimo de CNPJ) ----
note2 = '''---
tipo: autopecas
empresa: Alvo
cnpj_raiz: "11111111"
cnpj_matriz: 11.111.111/0001-00
montadoras_relacionadas:
  - "[[Scania]]"
  - "[[Volvo]]"
---
# Alvo
## 📋 Resumo executivo
Matriz 11.111.111/0001-00. Homônimo citado: 99.999.999/0001-00 (outra empresa).
## 💻 Presença digital
- site
## 🧾 Evidências consultadas e lacunas
- ok
'''
yd2 = v.parse_yaml(v.extract_frontmatter(note2)[0])
cands = v.build_index_candidates(yd2, note2)
roots = {''.join(ch for ch in c["CNPJ"] if ch.isdigit())[:8] for c in cands}
check(roots == {"11111111"}, "índice: só indexa a raiz-alvo (exclui homônimo 99999999)")
br = v.extract_truck_brands(yd2, note2)
check(br["SCANIA"] == "sim" and br["VOLVO"] == "sim" and br["DAF"] == "não", "índice: marcas via montadoras_relacionadas")

# ---- detect_gaps: ignora a seção 🧾 (evita caça-lacuna em loop) ----
ng = '''# X
## 💻 Presença digital
- e-commerce não localizado
## 🧾 Evidências consultadas e lacunas
### Lacunas identificadas
- faturamento não localizado
- headcount não localizado
'''
gaps = o.detect_gaps(ng)
check(len(gaps) == 1, "detect_gaps: conta só lacuna do corpo, ignora seção 🧾")

# ---- classificação de erro (529 transitório vs limite real) ----
check(o._is_transient("API Error: 529 Overloaded") and not o._is_usage_limit("529 Overloaded"),
      "erro: 529 = transitório (retry), não limite")
check(o._is_usage_limit("Claude usage limit reached") and not o._is_transient("Claude usage limit reached"),
      "erro: 'usage limit' = parada de plano (não transitório)")

# ---- registros: homônimo + canonicalização ----
check(bool(o.homonimo_warning(ROOT, "Compeças")), "registro: alerta de homônimo p/ Compeças")
al = o.load_aliases(ROOT)
check(al.get("Rei Coxins") == "Suporte Rei", "registro: dicionário de marcas (Rei Coxins->Suporte Rei)")

# ---- save_aliases: nunca zera/encolhe o registro (regressão: agy headless zerou marcas_aliases.json) ----
import tempfile, json as _json
_tmpd = Path(tempfile.mkdtemp()); (_tmpd / "registros").mkdir()
_ap = _tmpd / "registros" / "marcas_aliases.json"
_ap.write_text(_json.dumps({"A": "1", "B": "2", "C": "3"}), encoding="utf-8")
o.save_aliases(_tmpd, {})
check(len(_json.loads(_ap.read_text(encoding="utf-8"))) == 3, "save_aliases: dict vazio NÃO zera o registro")
o.save_aliases(_tmpd, {"A": "x"})
check(len(_json.loads(_ap.read_text(encoding="utf-8"))) >= 3, "save_aliases: registro menor NÃO encolhe (mescla)")
o.save_aliases(_tmpd, {"A": "1", "B": "2", "C": "3", "D": "4"})
check("D" in _json.loads(_ap.read_text(encoding="utf-8")), "save_aliases: cresce normalmente (aprende novo)")

# ---- agy: barrado headless no Windows (não pendura o orquestrador) ----
_r = o.invoke_agent({"engines": ["agy"]}, "x", "WebSearch", 0.1, 5, trigger="t")
check(_r["ok"] is False and "headless" in (_r.get("error") or ""), "agy: falha-rápido headless (não trava)")

# ---- gemini-api: sem key -> erro claro (não crasha, não chama rede) ----
import os as _os
_os.environ.pop("GEMINI_API_KEY", None); _os.environ.pop("GOOGLE_API_KEY", None)
check(o._gemini_api_key() == "" or isinstance(o._gemini_api_key(), str), "gemini-api: leitor de key não quebra")
if not o._gemini_api_key():   # só checa o caminho de erro se realmente não houver key no ambiente
    _g = o._invoke_gemini_api({"gemini_api_model": "gemini-2.5-flash"}, "oi", "WebSearch", 5)
    check(_g["ok"] is False and "GEMINI_API_KEY" in (_g.get("error") or ""), "gemini-api: sem key falha com motivo claro")

# ---- --canonizar: apply_aliases_to_text (registro -> notas existentes) ----
_al = {"Kolbenschmidt": "KS Kolbenschmidt", "KS": "KS Kolbenschmidt", "Bosch": "Bosch"}
_txt = "Fornece [[Kolbenschmidt]], [[KS]] e [[Bosch]]; cidade [[Scania]]."
_out, _ap = v.apply_aliases_to_text(_txt, _al)
check("[[KS Kolbenschmidt]]" in _out and "[[Kolbenschmidt]]" not in _out, "canonizar: [[Kolbenschmidt]]->[[KS Kolbenschmidt]]")
check("[[Scania]]" in _out, "canonizar: não toca marca fora do registro")
check(_ap.get("Bosch") is None, "canonizar: alias identidade (Bosch->Bosch) não conta como alteração")
check("[[KS Kolbenschmidt Kolbenschmidt]]" not in _out, "canonizar: não há dupla substituição/aninhamento")

# ---- --conformidade: note_conformidade (timestamp é o juiz) ----
_nova = "# X\n## ⚠️ Pontos de atenção\n- ok\n\n---\n_Nota gerada em 24/06/26 12:34:22 via Claude · 2 rodada(s) de busca._\n"
_cn = v.note_conformidade(_nova, {})
check(_cn["formato"] == "novo" and not _cn["issues"], "conformidade: rodapé HH:MM:SS = formato novo, sem pendência")
_antiga = "# X\n## ⚠️ Pontos de atenção\n- ok\n\n---\n_Nota gerada em 22/06/26 via Claude · 1 rodada(s) de busca._\n"
check(v.note_conformidade(_antiga, {})["formato"] == "antigo", "conformidade: rodapé só data = formato antigo")
_semrod = "# X\n## ⚠️ Pontos de atenção\n- ok\n"
check(v.note_conformidade(_semrod, {})["formato"] == "sem_rodape", "conformidade: sem rodapé detectado")
_selo = "# X\n## ⚠️ Pontos de atenção\n- a\n## ⚠️ Conferir antes de promover\n- b\n\n---\n_Nota gerada em 24/06/26 10:00:00 via Claude · 1 rodada(s) de busca._\n"
check(any("descontinuada" in i for i in v.note_conformidade(_selo, {})["issues"]), "conformidade: aponta selo descontinuado")
_2pontos = "# X\n## ⚠️ Pontos de atenção\n- a\n## ⚠️ Pontos de atenção\n- b\n"
check(any("duplicado" in i for i in v.note_conformidade(_2pontos, {})["issues"]), "conformidade: aponta Pontos de atenção duplicado")
_divazia = "# X\n## ⚠️ Divergências identificadas\n- Nenhuma divergência identificada.\n## ⚠️ Pontos de atenção\n- a\n"
check(any("vazia" in i for i in v.note_conformidade(_divazia, {})["issues"]), "conformidade: aponta Divergências vazia")
_divcheia = "# X\n## ⚠️ Divergências identificadas\n- Econodata erra CNPJ; JUCEPAR confirma.\n## ⚠️ Pontos de atenção\n- a\n"
check(not v.note_conformidade(_divcheia, {})["issues"] or all("Diverg" not in i for i in v.note_conformidade(_divcheia, {})["issues"]),
      "conformidade: Divergências COM conteúdo não é problema")
check(bool(v.note_conformidade("# X\nusa [[Kolbenschmidt]]", {"Kolbenschmidt": "KS Kolbenschmidt"})["marcas_nao_canon"]),
      "conformidade: aponta marca não canônica")

# ---- --merge-cautelas: funde selo, remove Divergências vazia, preserva R16 ----
_m1 = "---\ntipo: x\n---\n# X\n## ⚠️ Pontos de atenção\n\n- a\n\n## ⚠️ Conferir antes de promover\n\n- b\n\n---\n_Nota gerada em 24/06/26 10:00:00 via Claude · 1 rodada(s) de busca._\n"
_o1, _i1 = v.merge_caution_sections(_m1)
check(_o1.count("## ⚠️ Pontos de atenção") == 1 and "Conferir antes de promover" not in _o1, "merge: selo funde em Pontos de atenção")
check("- a" in _o1 and "- b" in _o1 and "_Nota gerada em" in _o1, "merge: preserva conteúdo + rodapé")
_m2 = "# X\n## ⚠️ Divergências identificadas\n\n- Nenhuma divergência identificada.\n\n## ⚠️ Pontos de atenção\n\n- risco\n"
_o2, _ = v.merge_caution_sections(_m2)
check("Divergências" not in _o2 and "- risco" in _o2, "merge: remove Divergências vazia, mantém Pontos")
_m3 = "# X\n## ⚠️ Divergências identificadas\n\n- Econodata erra CNPJ; JUCEPAR confirma.\n\n## ⚠️ Pontos de atenção\n\n- risco\n"
check(v.merge_caution_sections(_m3)[1]["changed"] is False, "merge: no-op com Pontos + Divergências cheia (não mexe)")
_m4 = "# X\n## ⚠️ Pontos de atenção\n\n- dup\n\n## ⚠️ Conferir antes de promover\n\n- dup\n- novo\n"
_o4, _ = v.merge_caution_sections(_m4)
check(_o4.count("- dup") == 1 and "- novo" in _o4, "merge: dedup linha exata entre seções")

# ---- E7: --canonizar em lote é dry-run; alvo único e --apply gravam ----
import tempfile as _tf
_d = Path(_tf.mkdtemp()); (_d / "new").mkdir(); (_d / "registros").mkdir()
(_d / "registros" / "marcas_aliases.json").write_text('{"DAF Trucks":"DAF"}', encoding="utf-8")
(_d / "new" / "A.md").write_text("x [[DAF Trucks]]", encoding="utf-8")
v.mode_canonizar(None, _d, apply_batch=False)
check((_d / "new" / "A.md").read_text(encoding="utf-8") == "x [[DAF Trucks]]", "E7: lote sem --apply NÃO grava (dry-run)")
v.mode_canonizar(None, _d, apply_batch=True)
check("[[DAF]]" in (_d / "new" / "A.md").read_text(encoding="utf-8"), "E7: lote com --apply grava")
(_d / "new" / "B.md").write_text("y [[DAF Trucks]]", encoding="utf-8")
v.mode_canonizar(str(_d / "new" / "B.md"), _d, apply_batch=False)
check("[[DAF]]" in (_d / "new" / "B.md").read_text(encoding="utf-8"), "E7: alvo único grava mesmo sem --apply")

# ---- E8: prompt de canon embute a política de marcas ----
_cp = o._canon_prompt("1. Philips\n2. IVA")
check("Koninklijke" in _cp and "IVA Autopeças" in _cp and "razão social" in _cp.lower(),
      "E8: prompt de canon contém as regras da política")

# ---- E1: validação de CNPJ (dígitos verificadores) ----
check(v.valida_cnpj("11.222.333/0001-81"), "E1: CNPJ válido (com máscara)")
check(v.valida_cnpj("11222333000181"), "E1: CNPJ válido (sem máscara)")
check(not v.valida_cnpj("11.222.333/0001-80"), "E1: dígito verificador errado é inválido")
check(not v.valida_cnpj("00000000000000"), "E1: todos os dígitos iguais é inválido")
check(not v.valida_cnpj("123"), "E1: tamanho errado é inválido")
check(o.valida_cnpj("11222333000181") and o.valida_cnpj("14930555000147"),
      "E1: orquestrador valida CNPJ real (DB Truck)")
check(o.valida_cnpj("11222333000181") == v.valida_cnpj("11222333000181"),
      "E1: cópia do orquestrador e do validador concordam")

# ---- E3: cache de claims (sem LLM nos testes) ----
import tempfile as _tf3
_p3 = Path(_tf3.mkdtemp()) / "n.md"
_p3.write_text("- Fundada em 2007 em Curitiba ✅\n- Atende a marca [[Scania]] no balcão ✅\n", encoding="utf-8")
_claims3 = o.extract_confirmed_claims(_p3.read_text(encoding="utf-8"), 10)
_cfg3 = {"max_claims": 25, "panel_max_claims": 10, "deep": False, "editorial_min_verified": 0.4}
_adv3 = o.adversarial_review(_cfg3, "X", "0", _p3, cache_confirmadas=set(_claims3))
check(_adv3["cost"] == 0.0 and _adv3["usou_cache"] and _adv3["verified"] == _adv3["total"] == len(_claims3),
      "E3: cache cobre tudo -> painel não roda, tudo verificado, custo 0")
_p3b = Path(_tf3.mkdtemp()) / "vazia.md"
_p3b.write_text("# Sem afirmações\n- texto qualquer sem marcador\n", encoding="utf-8")
_adv3b = o.adversarial_review(_cfg3, "X", "0", _p3b, cache_confirmadas=None)
check(_adv3b["usou_cache"] is False and _adv3b["cost"] == 0.0 and _adv3b["total"] == 0,
      "E3: sem claims -> retorno imediato, usou_cache=False (caminho normal preservado)")

# ---- E5: guard de identidade (nome+cidade) ----
check(v.mesma_empresa("JC Diesel", "Sorocaba-SP", "VS Diesel", "Sorocaba-SP")[0] is False,
      "E5: JC Diesel ≠ VS Diesel (nomes divergentes)")
check(v.mesma_empresa("Compeças", "Barreiras-BA", "Compeças Multimarca", "Cuiabá-MT")[0] is False,
      "E5: Compeças/BA ≠ Compeças Multimarca/MT")
check(v.mesma_empresa("DB Truck", "Curitiba-PR",
                      "DB Truck Comércio e Importação de Peças Ltda", "Curitiba-PR")[0] is True,
      "E5: nome curto = razão social, mesma cidade")
check("HOMÔNIMO" in v.mesma_empresa("Ideal", "Toledo-PR", "Ideal", "Cuiabá-MT")[2],
      "E5: nome igual + cidade diferente -> sinaliza homônimo")
_f5 = v.auditar_identidade({"cnpj_raiz": "08952502"},
        "Matriz 08.952.502/0001-24 e filial 08.952.502/0002-05; sócio também em 03.785.046/0001-51.")
check(any("03.785.046" in f for f in _f5) and all("08.952.502" not in f for f in _f5),
      "E5: flag de CNPJ de raiz diferente (ignora os do alvo)")

# ---- E6/AP13: YAML colável puro (limpa YAML, NÃO toca no corpo) ----
_ap = '''---
empresa: Teste
capital_social: 50000 ✅
porte: ME (provável)
montadoras:
  - "[[Scania]]"
---
# Teste
## 📋 Resumo executivo
Fatura R$ 33 mi (estimado) e atende [[Scania]] ✅ na linha pesada.
'''
_ydap = v.parse_yaml(v.extract_frontmatter(_ap)[0])
_outap, _fxap = v.normalize_note(_ap, _ydap)
_ysap = v.extract_frontmatter(_outap)[0]
check('✅' not in _ysap and 'provável' not in _ysap, "E6/AP13: YAML sem emoji/hedge (pega)")
check('[[Scania]] ✅' in _outap, "E6/AP13: emoji do CORPO preservado (não-toca)")
check('(estimado)' in _outap, "E6/AP13: parêntese legítimo do corpo preservado (não-toca)")
check(v.parse_yaml(_ysap).get('empresa') == 'Teste' and 'capital_social' in v.parse_yaml(_ysap),
      "E6/AP13: guardrail — YAML ainda parseia e mantém as chaves")
check(any('AP13' in f for f in _fxap), "E6/AP13: auto-fix registrado em fixes")

# ---- cidades: wikilink na coluna Cidade-UF da tabela de Unidades (presença física = positiva) ----
_un = '''---
empresa: X
---
# X
## 🏢 Unidades identificadas
| # | Cidade-UF | CNPJ | Obs |
|---|---|---|---|
| 1 | [[Goiânia-GO]] | 11.111.111/0001-00 | Matriz |
| 2 | Cuiabá-MT | 11.111.111/0002-00 | Baixada ❌ |
## 💻 Presença digital
Não atua em São Paulo-SP (sem filial).
'''
_ydun = v.parse_yaml(v.extract_frontmatter(_un)[0])
_outun, _fxun = v.normalize_note(_un, _ydun)
check('[[Cuiabá-MT]]' in _outun, "cidades: linka Cidade-UF baixada na tabela de Unidades (pega)")
check(_outun.count('[[Goiânia-GO]]') == 1, "cidades: não duplica wikilink já existente")
check('[[São Paulo-SP]]' not in _outun, "cidades: NÃO linka cidade fora da tabela de Unidades (não-toca)")

# ---- --registro-check: detecta circular / cadeia / casing ----
_reg = {"A": "B", "B": "A", "X": "Y", "Y": "Z", "Z": "Z", "Cofap": "Cofap", "COFAP": "COFAP"}
_ri = v.registro_integridade(_reg)
check(any("A" in c and "B" in c for c in _ri["circular"]), "registro-check: detecta circular A<->B")
check(any(t[0] == "X" for t in _ri["cadeia"]), "registro-check: detecta cadeia X->Y->Z")
check(any(set(g) == {"COFAP", "Cofap"} for g in _ri["casing"]), "registro-check: detecta casing duplicado")
_ok = v.registro_integridade({"A": "A", "B": "C", "C": "C"})
check(not _ok["circular"] and not _ok["cadeia"] and not _ok["casing"], "registro-check: registro limpo = sem problemas")

print(f"\n{'='*40}\nRESULTADO: {PASS} ok, {FAIL} falha(s)")
sys.exit(1 if FAIL else 0)
