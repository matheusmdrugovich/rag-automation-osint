import os
import sys
import csv
import json
import re
import argparse
import unicodedata
from pathlib import Path
from datetime import datetime

# Optional dependency for Excel
try:
    import openpyxl
    from openpyxl.styles import Font, Alignment
    from openpyxl.worksheet.datavalidation import DataValidation
    HAS_OPENPYXL = True
except ImportError:
    HAS_OPENPYXL = False

def resolve_root(root_arg):
    if root_arg:
        return Path(root_arg).resolve()
    return Path(os.getcwd()).resolve()

def load_control_csv(root_path):
    csv_path = root_path / "controle_notas_osint_new.csv"
    if not csv_path.exists():
        return []
    
    rows = []
    with open(csv_path, mode='r', encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append(row)
    return rows

def read_note(root_path, file_rel_path):
    note_path = Path(file_rel_path)
    if not note_path.is_absolute():
        note_path = root_path / file_rel_path
    if not note_path.exists():
        return None
    with open(note_path, mode='r', encoding='utf-8') as f:
        return f.read()

def extract_frontmatter(content):
    if not content:
        return None, ""
    match = re.search(r'^---\s*\n(.*?)\n---\s*\n', content, re.DOTALL)
    if match:
        return match.group(1), content[match.end():]
    return None, content

def parse_yaml(yaml_str):
    """Minimal YAML parser for key-value, basic lists, and one-level nesting."""
    if not yaml_str:
        return {}
    
    data = {}
    lines = yaml_str.split('\n')
    current_parent = None
    last_key = None
    
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        
        indent = len(line) - len(line.lstrip())
        
        # List items
        list_match = re.match(r'^\s*-\s*(.*)', line)
        if list_match and last_key:
            val = list_match.group(1).strip()
            if val.startswith('"') and val.endswith('"'): val = val[1:-1]
            elif val.startswith("'") and val.endswith("'"): val = val[1:-1]
            
            if current_parent:
                if last_key == current_parent:
                    if not isinstance(data[current_parent], list): data[current_parent] = []
                    data[current_parent].append(val)
                else:
                    if not isinstance(data[current_parent].get(last_key), list): data[current_parent][last_key] = []
                    data[current_parent][last_key].append(val)
            else:
                if not isinstance(data.get(last_key), list): data[last_key] = []
                data[last_key].append(val)
            continue

        # Key: value
        match = re.match(r'^([\w_]+):\s*(.*)', stripped)
        if match:
            key = match.group(1)
            value = match.group(2).strip()
            if ' #' in value: value = value.split(' #')[0].strip()
            
            parsed_val = value
            if value.lower() == 'true': parsed_val = True
            elif value.lower() == 'false': parsed_val = False
            elif value.startswith('"') and value.endswith('"'): parsed_val = value[1:-1]
            elif value.startswith("'") and value.endswith("'"): parsed_val = value[1:-1]
            elif (value.startswith('[') and value.endswith(']')):
                inner = value[1:-1].strip()
                parsed_val = [v.strip().strip('"').strip("'") for v in inner.split(',')] if inner else []
            elif value == '': parsed_val = None
            else:
                try:
                    if '.' in value: parsed_val = float(value)
                    else: parsed_val = int(value)
                except ValueError: parsed_val = value

            if indent == 0:
                data[key] = parsed_val
                current_parent = key if parsed_val is None else None
                last_key = key
            elif indent > 0 and current_parent:
                if not isinstance(data[current_parent], dict): data[current_parent] = {}
                data[current_parent][key] = parsed_val
                last_key = key
            continue
    return data

def validate_yaml_rules(yaml_data, yaml_str):
    bloqueadores = []
    alertas = []
    if not yaml_data:
        bloqueadores.append("YAML frontmatter ausente ou inválido")
        return bloqueadores, alertas

    cnpj_raiz = yaml_data.get('cnpj_raiz')
    if cnpj_raiz is None: bloqueadores.append("Campo 'cnpj_raiz' ausente")
    elif not isinstance(cnpj_raiz, str): bloqueadores.append("'cnpj_raiz' deve ser string (entre aspas)")
    elif not re.match(r'^\d{8}$', str(cnpj_raiz)): bloqueadores.append("'cnpj_raiz' deve ter exatamente 8 dígitos")

    if 'ecommerce' in yaml_data and not isinstance(yaml_data['ecommerce'], bool):
        bloqueadores.append("'ecommerce' deve ser booleano (true/false)")

    if yaml_data.get('funcionarios') == 0:
        bloqueadores.append("'funcionarios: 0' detectado sem evidência real explícita (bloqueador Gate 0)")

    for line in yaml_str.split('\n'):
        if ':' in line and ' #' in line.split(':', 1)[-1]:
            bloqueadores.append("Detectado comentário inline '#' no YAML (proibido pela AP13)")
    
    if re.search(r'[✅🔵🟡⚠️❌]', yaml_str):
        bloqueadores.append("Detectadas tags emoji no YAML (proibido pela AP13)")

    return bloqueadores, alertas

def load_perfil(root_path, tipo):
    """Carrega o perfil de validação por categoria (perfis/<tipo>.json), merge sobre _base.json."""
    pdir = root_path / "perfis"
    perfil = {}
    for name in ("_base", tipo):
        if not name:
            continue
        p = pdir / f"{name}.json"
        if p.exists():
            try:
                perfil.update(json.loads(p.read_text(encoding="utf-8")))
            except Exception:
                pass
    return perfil

def validate_gate0(content, yaml_data, perfil_secoes=None):
    bloqueadores = []
    alertas = []
    # Seções obrigatórias: do PERFIL por categoria se fornecido; senão o default canônico.
    # Validação por emoji canônico (aceita variantes editoriais legítimas). Resumo executivo exato.
    if perfil_secoes:
        required_sections = [(rgx, nome) for rgx, nome in perfil_secoes]
    else:
        required_sections = [
            (r'^#\s+\S', "Título H1"),
            (r'^##\s+📋\s+Resumo executivo', "Resumo executivo (📋, 1ª seção)"),
            (r'^##\s.*(🏢|[Ee]strutura)', "Estrutura (🏢 / 'Estrutura')"),
            (r'^##\s.*(💻|[Dd]igital|e-?commerce|[Pp]lataforma|[Cc]anais)', "Presença/Plataforma digital (💻)"),
            (r'^##\s.*(🧾|[Ee]vid[êe]ncia|[Ff]ontes consultadas)', "Evidências/Fontes (🧾)")
        ]
    for pattern, name in required_sections:
        if not re.search(pattern, content, re.MULTILINE):
            bloqueadores.append(f"Seção obrigatória ausente ou mal formatada: {name}")

    if not yaml_data.get('tipo'): bloqueadores.append("Tipo real de empresa não definido no YAML")

    if re.search(r'^##\s+🔁\s+Mudanças vs\. Rodada', content, re.MULTILINE):
        bloqueadores.append("Histórico de rodadas detectado. Limpar para o vault (Anti-rastro).")

    return bloqueadores, alertas

# Mapa: coluna do índice -> variantes de nome de montadora (marcas de CAMINHÃO pesado)
BRAND_COLS = {
    "SCANIA": ["scania"],
    "VOLVO": ["volvo"],
    "MERCEDES": ["mercedes-benz", "mercedes benz", "mercedes", "mb"],
    "DAF": ["daf"],
    "IVECO": ["iveco"],
    "VW/MAN": ["volkswagen", "vw", "vwco", "man"],
}

def _clean_wikilinks(v):
    if v is None: return []
    items = v if isinstance(v, list) else [v]
    out = []
    for it in items:
        s = re.sub(r'[\[\]]', '', str(it)).strip().lower()
        if s: out.append(s)
    return out

def extract_truck_brands(yaml_data, content):
    """Marcas de caminhão atendidas — AUTORITATIVO via YAML (sem falso positivo de prosa).
    Prioridade: marcas_caminhao_atendidas > montadoras_relacionadas > seção 🔩 (fallback)."""
    src = yaml_data.get('marcas_caminhao_atendidas') or yaml_data.get('montadoras_relacionadas')
    names = _clean_wikilinks(src)
    result = {}
    if names:
        for col, variants in BRAND_COLS.items():
            hit = any(re.search(r'\b' + re.escape(var) + r'\b', nm) for nm in names for var in variants)
            result[col] = "sim" if hit else "não"
        return result
    sec = re.search(r'##\s+🔩\s+Marcas e fornecedores.*?(?=^##\s|\Z)', content, re.DOTALL | re.MULTILINE)
    text = sec.group(0).lower() if sec else ""
    if text:
        for col, variants in BRAND_COLS.items():
            result[col] = "sim" if any(re.search(r'\b' + re.escape(var) + r'\b', text) for var in variants) else "não localizado"
        return result
    return {col: "não localizado" for col in BRAND_COLS}

def _yaml_bool_flag(yaml_data, key):
    """'sim'/'não' se o booleano existir no YAML; None se ausente."""
    if key in yaml_data and isinstance(yaml_data[key], bool):
        return "sim" if yaml_data[key] else "não"
    return None

def validate_quality_rules(content):
    """Regras de qualidade editorial (feedback do usuário): R22/R24/R4."""
    bloqueadores = []
    alertas = []
    # R24 — lacuna autoconfessada por "falta de rodada"
    if re.search(r'nesta rodada', content, re.IGNORECASE):
        bloqueadores.append("Lacuna autoconfessada ('nesta rodada') — fazer rodada adicional e trazer o dado (R24).")
    # R22 — seção/subseção dedicada à Drugovich (deve ir só no Resumo executivo)
    if re.search(r'^#{2,4}\s+[^\n]*Drugovich', content, re.MULTILINE | re.IGNORECASE):
        bloqueadores.append("Seção/quadro dedicado à Drugovich — mover para o Resumo executivo (R22).")
    # R4 — wikilink em informação negativa/ausência (alta precisão; ignora "não confundir")
    neg = []
    NEG_VERB = re.compile(r'\bn[ãa]o\s+(trabalha|atende|fornece|distribui|possui|comercializa|representa|integra|é\s+(filiad|associad)|tem\s+(rela|v[íi]ncul))\w*\b[^.\n]{0,40}\[\[', re.IGNORECASE)
    NEG_SEM = re.compile(r'\bsem\s+(men[çc][ãa]o|rela[çc][ãa]o|filia[çc][ãa]o|v[íi]nculo|presen[çc]a|representa[çc][ãa]o)\b[^.\n]{0,40}\[\[', re.IGNORECASE)
    NEG_X = re.compile(r'\[\[[^\]]+\]\][^.\n]{0,15}❌|❌[^.\n]{0,40}\[\[')
    for line in content.split('\n'):
        if '[[' not in line:
            continue
        if NEG_X.search(line) or NEG_VERB.search(line) or NEG_SEM.search(line):
            neg.append(line.strip()[:90])
    if neg:
        bloqueadores.append(f"Wikilink em informação negativa/ausência ({len(neg)} ocorrência(s)) — usar texto sem wikilink (R4). Ex.: {neg[0]}")
    return bloqueadores, alertas

def _norm_url(s):
    s = re.sub(r'[`\[\]<>]', '', str(s)).strip().rstrip('/')
    if not s:
        return ""
    if not re.match(r'^https?://', s, re.IGNORECASE):
        s = "https://" + s
    return s

def _dedup(seq):
    seen, out = set(), []
    for x in seq:
        if x and x not in seen:
            seen.add(x); out.append(x)
    return out

def extract_sites(yaml_data, digital_text):
    """Sites para o índice — YAML autoritativo (sites/site_oficial) > URL na prosa > domínio nu."""
    ysites = yaml_data.get('sites') or yaml_data.get('site_oficial')
    out = []
    if isinstance(ysites, list):
        out = [_norm_url(s) for s in ysites if str(s).strip()]
    elif isinstance(ysites, str) and ysites.strip():
        out = [_norm_url(ysites)]
    if not out and digital_text:
        urls = re.findall(r'https?://[^\s)\]]+', digital_text)
        if not urls:
            bare = re.findall(r'\b(?:[a-z0-9-]+\.)+(?:com\.br|net\.br|ind\.br|org\.br|com|net|org)\b',
                              digital_text, re.IGNORECASE)
            urls = [_norm_url(b) for b in bare if '@' not in b and 'gupy.io' not in b.lower()]
        out = urls
    return _dedup(out)

def valida_cnpj(cnpj):
    """Valida CNPJ pelos dígitos verificadores. Aceita com/sem máscara. Retorna bool.
    NÃO é consulta de existência (sem API) — só checa se os 14 dígitos são internamente válidos."""
    n = re.sub(r'\D', '', str(cnpj or ''))
    if len(n) != 14 or n == n[0] * 14:
        return False
    def _dv(base, pesos):
        r = sum(int(d) * p for d, p in zip(base, pesos)) % 11
        return '0' if r < 2 else str(11 - r)
    d1 = _dv(n[:12], [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    d2 = _dv(n[:12] + d1, [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    return n[12:] == d1 + d2

_STOP_NOME = {'ltda', 'me', 'epp', 'eireli', 'sa', 's', 'a', 'cia', 'comercio', 'comercial',
              'de', 'do', 'da', 'e', 'distribuidora', 'distribuidor', 'autopecas', 'pecas', 'auto'}

def normaliza_nome(s):
    """tokens distintivos do nome (sem acento, sem sufixo jurídico/genérico)."""
    s = unicodedata.normalize('NFKD', str(s or '')).encode('ascii', 'ignore').decode().lower()
    s = re.sub(r'[^a-z0-9 ]', ' ', s)
    return [t for t in s.split() if t and t not in _STOP_NOME]

def _cidade_norm(s):
    return re.sub(r'[^a-z]', '', unicodedata.normalize('NFKD', str(s or '')).encode('ascii', 'ignore').decode().lower())

def mesma_empresa(nome_a, cidadeuf_a, nome_b, cidadeuf_b):
    """Decide se dois nomes+cidades são a MESMA empresa. Retorna (match: bool, sim: float, motivo: str).
    Cidade-UF decide: nome parecido + cidade diferente = HOMÔNIMO. NÃO descarta nada — guard p/ sinalizar."""
    ta, tb = set(normaliza_nome(nome_a)), set(normaliza_nome(nome_b))
    if not ta or not tb:
        return (False, 0.0, "nome insuficiente")
    sim = len(ta & tb) / max(1, min(len(ta), len(tb)))   # contenção do nome mais curto
    ca, cb = _cidade_norm(cidadeuf_a), _cidade_norm(cidadeuf_b)
    cidade_ok = bool(ca and cb and ca == cb)
    cidade_div = bool(ca and cb and ca != cb)
    if sim >= 0.6 and cidade_div:
        return (False, sim, "nome similar MAS cidade-UF diverge — possível HOMÔNIMO")
    if sim >= 0.6:
        return (True, sim, "nome compatível" + (" e cidade bate" if cidade_ok else "; cidade não confirmada"))
    return (False, sim, "nomes divergentes")

def auditar_identidade(yaml_data, content):
    """Red-flags de identidade (determinístico, só sinaliza). Retorna lista de avisos."""
    flags = []
    raiz = re.sub(r'\D', '', str(yaml_data.get('cnpj_raiz') or ''))[:8]
    cnpjs = sorted(set(re.findall(r'\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}', content)))
    if raiz:
        outras = [c for c in cnpjs if re.sub(r'\D', '', c)[:8] != raiz]
        if outras:
            flags.append("CNPJs de raiz diferente do alvo citados — verificar se é grupo econômico ou homônimo: "
                         + ", ".join(outras[:8]))
    return flags

def build_index_candidates(yaml_data, content):
    tipo_map = {
        "grupo_autopecas": "Autopeças", "autopecas": "Autopeças", "distribuidor": "Distribuidores de Peças",
        "concessionaria": "Concessionários", "oficina": "Oficinas", "fabricante": "Fabricantes",
        "transportadora": "Transportadoras", "frotista": "Empresas diversas com frota",
        "associacao": "Associações", "posto": "Postos", "pessoa": "Pessoas", "cerealista": "Cerealistas"
    }
    tipo_raw = yaml_data.get('tipo', 'lacuna')
    grupo = tipo_map.get(tipo_raw, tipo_raw.capitalize() if tipo_raw != 'lacuna' else 'lacuna')
    
    brands = extract_truck_brands(yaml_data, content)

    # MARCA PRÓPRIA: campo marca_propria preenchido (não vazio) = sim
    mp = yaml_data.get('marca_propria')
    marca_propria = "sim" if (mp and (not isinstance(mp, list) or any(mp))) else "não"

    base_candidate = {
        "Grupo": grupo, "Nome Fantasia": yaml_data.get('empresa', 'lacuna'), "Razão Social": "lacuna",
        "CNPJ": "lacuna", "Cidade": "lacuna", "UF": "lacuna", "Site1": "lacuna", "Site2": "", "Site3": "",
        "Site4": "", "Site5": "", "Site6": "", "Instagram": "não localizado", "Facebook": "não localizado",
        "LinkedIn": "não localizado", "COTAÇÃO-ONLINE": "não localizado", "E-COMMERCE": "não",
        "LINK": "lacuna", "PREÇOS ABERTOS AO PÚBLICO": "não localizado",
        "SCANIA": brands["SCANIA"], "VOLVO": brands["VOLVO"], "MERCEDES": brands["MERCEDES"],
        "DAF": brands["DAF"], "IVECO": brands["IVECO"], "VW/MAN": brands["VW/MAN"],
        "MARCA-PRÓPRIA": marca_propria, "CATÁLOGO-ONLINE": "não localizado",
        "observacao": ""
        }

    # Flags comerciais — YAML autoritativo
    if yaml_data.get('ecommerce') is True: base_candidate["E-COMMERCE"] = "sim"
    elif yaml_data.get('ecommerce') is False: base_candidate["E-COMMERCE"] = "não"
    cot = _yaml_bool_flag(yaml_data, 'cotacao_online')
    if cot: base_candidate["COTAÇÃO-ONLINE"] = cot
    pp = _yaml_bool_flag(yaml_data, 'precos_publicos')
    if pp: base_candidate["PREÇOS ABERTOS AO PÚBLICO"] = pp
    cat = _yaml_bool_flag(yaml_data, 'catalogo_online')
    if cat: base_candidate["CATÁLOGO-ONLINE"] = cat

    # Sites e redes — seção digital tolerante (emoji 💻 OU keyword), igual ao gate
    dig_hdr = re.search(r'^##\s+(?:💻|[^\n]*(?:[Dd]igital|[Pp]lataforma|[Pp]resença digital|[Cc]anais))[^\n]*$',
                        content, re.MULTILINE)
    text = ""
    if dig_hdr:
        nxt = re.search(r'^##\s', content[dig_hdr.end():], re.MULTILINE)
        text = content[dig_hdr.start(): dig_hdr.end() + (nxt.start() if nxt else len(content))]

    # Sites: YAML autoritativo > prosa (URL ou domínio nu)
    sites = extract_sites(yaml_data, text)
    for i, url in enumerate(sites[:6]):
        base_candidate[f"Site{i+1}"] = url
        if i == 0: base_candidate["LINK"] = url

    # Redes sociais — YAML (instagram/facebook/linkedin) ou detecção na prosa
    low = text.lower()
    if yaml_data.get('instagram') or "instagram.com" in low: base_candidate["Instagram"] = "sim"
    if yaml_data.get('facebook') or "facebook.com" in low: base_candidate["Facebook"] = "sim"
    if yaml_data.get('linkedin') or "linkedin.com" in low: base_candidate["LinkedIn"] = "sim"
    if not cot and any(w in low for w in ["cotação", "whatsapp", "pedido"]):
        base_candidate["COTAÇÃO-ONLINE"] = "sim"

    candidates = []
    all_cnpjs = re.findall(r'\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}', content)
    raiz_alvo = re.sub(r'\D', '', str(yaml_data.get('cnpj_raiz') or ''))
    lines = content.split('\n')
    active_cnpjs = []
    for cnpj in set(all_cnpjs):
        # Indexar SOMENTE unidades da empresa-alvo (raiz == cnpj_raiz). Homônimos/outras
        # empresas citadas no corpo (desambiguação) NÃO entram no índice.
        if raiz_alvo and re.sub(r'\D', '', cnpj)[:8] != raiz_alvo:
            continue
        # Filtrar baixada apenas quando 'baixada' está PRÓXIMA do CNPJ (mesma cláusula),
        # evitando que uma linha longa citando outra unidade derrube uma ativa.
        is_baixada = False
        for line in lines:
            if cnpj in line:
                idx = line.lower().find('baixada')
                if idx != -1 and abs(idx - line.find(cnpj)) <= 60:
                    is_baixada = True
                    break
        if not is_baixada:
            active_cnpjs.append(cnpj)

    for cnpj in active_cnpjs:
        cand = base_candidate.copy()
        cand["CNPJ"] = cnpj
        rs = yaml_data.get('razao_social')
        cand["Razão Social"] = rs[0] if isinstance(rs, list) and rs else (rs if isinstance(rs, str) else "lacuna")
        
        # Branch specific City/UF
        for line in lines:
            if cnpj in line and '|' in line:
                match = re.search(r'\[\[(.*?)-([A-Z]{2})\]\]', line)
                if match:
                    cand["Cidade"], cand["UF"] = match.groups()
                else:
                    parts = [p.strip() for p in line.split('|')]
                    for p in parts:
                        if len(p) == 2 and p.isalpha() and p.isupper(): cand["UF"] = p
        
        if cand["Cidade"] == "lacuna":
            sede = yaml_data.get('sede', {})
            c_str = sede.get('operacional', sede.get('cadastral', 'lacuna')) if isinstance(sede, dict) else sede
            m = re.search(r'\[\[(.*)-([A-Z]{2})\]\]', str(c_str))
            if m: cand["Cidade"], cand["UF"] = m.groups()
            else: cand["Cidade"] = str(c_str).replace('[[', '').replace(']]', '')

        if not any(c["CNPJ"] == cand["CNPJ"] for c in candidates):
            candidates.append(cand)

    if not candidates:
        cand = base_candidate.copy()
        cand["CNPJ"] = yaml_data.get('cnpj_matriz', 'lacuna')
        sede = yaml_data.get('sede', {})
        c_str = sede.get('operacional', sede.get('cadastral', 'lacuna')) if isinstance(sede, dict) else sede
        m = re.search(r'\[\[(.*)-([A-Z]{2})\]\]', str(c_str))
        if m: cand["Cidade"], cand["UF"] = m.groups()
        candidates.append(cand)

    return candidates

def score_result(bloqueadores, alertas, candidate, content, yaml_data):
    if not content or len(content.strip()) < 100 or not yaml_data: return 0
    score = 100
    for b in bloqueadores:
        if "Seção obrigatória" in b: score -= 10
        elif "YAML" in b: score -= 15
        else: score -= 5
    for a in alertas: score -= 3
    if candidate.get("CNPJ") == "lacuna": score -= 10
    if len(content) < 1500: score -= 10
    return max(0, min(100, score))

def save_bak(file_path):
    if not os.path.exists(file_path): return
    bdir = Path(__file__).resolve().parent / ".osint_runtime" / "backups"
    bdir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    bak_path = bdir / f"{Path(file_path).name}.bak_{ts}"
    with open(file_path, 'rb') as f, open(bak_path, 'wb') as b:
        b.write(f.read())

def mode_fila(xlsx_path, root_path):
    if not HAS_OPENPYXL:
        print("ERRO: openpyxl não instalado. Rode 'pip install openpyxl'.")
        return
    
    save_bak(xlsx_path)
    wb = openpyxl.load_workbook(xlsx_path)
    ws = wb.active
    
    # Load index CNPJs
    index_path = root_path / "indice-notas.csv"
    existing_cnpjs = set()
    if index_path.exists():
        with open(index_path, 'r', encoding='utf-8') as f:
            reader = csv.reader(f)
            for row in reader:
                if len(row) > 3: existing_cnpjs.add(re.sub(r'\D', '', row[3]))

    updated = 0
    for row_idx in range(2, ws.max_row + 1):
        cnpj_cell = ws.cell(row=row_idx, column=1)
        situacao_cell = ws.cell(row=row_idx, column=3)
        
        if not cnpj_cell.value or situacao_cell.value == 'exemplo': continue
        
        cnpj_clean = re.sub(r'\D', '', str(cnpj_cell.value))
        if situacao_cell.value == 'novo':
            if cnpj_clean in existing_cnpjs:
                situacao_cell.value = 'ja_existia'
            else:
                situacao_cell.value = 'em_andamento'
            updated += 1
            ws.cell(row=row_idx, column=6).value = datetime.now().strftime('%Y-%m-%d')

    wb.save(xlsx_path)
    print(f"Fila atualizada: {updated} registros processados.")

def mode_indexar(note_path, root_path):
    note_path = Path(note_path)
    content = read_note(root_path, note_path)
    if not content:
        print(f"ERRO: Nota {note_path} não encontrada.")
        return
    
    yaml_str, body = extract_frontmatter(content)
    yaml_data = parse_yaml(yaml_str)
    candidates = build_index_candidates(yaml_data, content)
    
    index_path = root_path / "indice-notas.csv"
    save_bak(index_path)
    
    existing_cnpjs = set()
    if index_path.exists():
        with open(index_path, 'r', encoding='utf-8') as f:
            reader = csv.reader(f)
            for row in reader:
                if len(row) > 3: existing_cnpjs.add(re.sub(r'\D', '', row[3]))
    
    added = 0
    header = ["Grupo","Nome Fantasia","Razão Social","CNPJ","Cidade","UF","Site1","Site2","Site3","Site4","Site5","Site6","Instagram","Facebook","LinkedIn","COTAÇÃO-ONLINE","E-COMMERCE","LINK","PREÇOS ABERTOS AO PÚBLICO","SCANIA","VOLVO","MERCEDES","DAF","IVECO","VW/MAN","MARCA-PRÓPRIA","CATÁLOGO-ONLINE","observacao"]
    
    write_header = not index_path.exists()
    
    with open(index_path, 'a', encoding='utf-8', newline='') as f:
        writer = csv.writer(f, quoting=csv.QUOTE_ALL)
        if write_header: writer.writerow(header)
        for cand in candidates:
            cnpj_clean = re.sub(r'\D', '', cand["CNPJ"])
            if cnpj_clean and cnpj_clean not in existing_cnpjs:
                row = [cand.get(h, "") for h in header]
                writer.writerow(row)
                existing_cnpjs.add(cnpj_clean)
                added += 1
                
    print(f"Indexação concluída: {added} novas unidades adicionadas ao índice.")

# ============================================================
# LINT DE IDIOMA (pt-BR) — alta precisão, ignora URLs e code spans
# ============================================================
LANG_EN = re.compile(r'(?<!-)\b(and|the|with|from|which|that|will be|has been)\b(?!-)')

def validate_language(content):
    bloqueadores = []
    alertas = []
    scan = re.sub(r'https?://\S+', '', content)   # ignora URLs
    scan = re.sub(r'`[^`]*`', '', scan)           # ignora inline code
    found = sorted(set(m.group(0) for m in LANG_EN.finditer(scan)))
    cnt = len(LANG_EN.findall(scan))
    if found:
        bloqueadores.append(
            f"Contaminação de idioma EN ({cnt} ocorrência(s): {', '.join(found[:8])}). "
            f"Vault é estritamente pt-BR — substituir por equivalentes em português.")
    return bloqueadores, alertas

# ============================================================
# NORMALIZADOR DETERMINÍSTICO (auto-fix seguro)
# ============================================================
EXE_HDR = '## \U0001F4CB Resumo executivo'

def _fm_end(t):
    m = re.match(r'^---\s*\n.*?\n---\s*\n', t, re.DOTALL)
    return m.end() if m else 0

def _resumo_spans(t):
    out = []
    for m in re.finditer(r'^##\s+\U0001F4CB\s+Resumo( executivo)?\s*$', t, re.MULTILINE):
        nxt = re.search(r'^##\s', t[m.end():], re.MULTILINE)
        end = m.end() + nxt.start() if nxt else len(t)
        out.append({'start': m.start(), 'hdr_end': m.end(), 'end': end,
                    'exec': bool(m.group(1)), 'body': t[m.end():end].strip('\n')})
    return out

def _rm_section(t, s):
    st = s['start']
    while st > 0 and t[st-1] == '\n' and t[st-2:st-1] == '\n':
        st -= 1
    return t[:st] + t[s['end']:]

AP13_EMOJI = re.compile(r'[✅🔵🟡⚠️❌]')
AP13_HEDGE = re.compile(r'\s*\((?:a confirmar|prov[áa]vel|prov\.|estimad[oa]|aprox\.?|incerto|'
                        r'n[ãa]o confirmad[oa]|a verificar)\)', re.I)

def _ap13_clean_yaml(yaml_str):
    """AP13: remove emoji-tags e hedges de VALORES do YAML (whitelist conservadora). Retorna (novo, mudou)."""
    out, changed = [], False
    for line in yaml_str.split('\n'):
        new = AP13_HEDGE.sub('', AP13_EMOJI.sub('', line))
        new = re.sub(r'[ \t]+$', '', new)   # tira espaço sobrando, sem mexer na indentação
        if new != line:
            changed = True
        out.append(new)
    return '\n'.join(out), changed

_CITY_UF_RE = re.compile(r"^[A-Za-zÀ-ÿ][\wÀ-ÿ .'/-]*-[A-Z]{2}$")

def _link_unidades_cidades(content):
    """Wikilinka a coluna Cidade-UF na tabela 'Unidades identificadas' (presença física = info POSITIVA,
    mesmo de filial baixada). Determinístico: só linhas numeradas da tabela, só a 2ª célula, só City-UF puro."""
    out, insec, n = [], False, 0
    for ln in content.split('\n'):
        if ln.startswith('## '):
            insec = 'nidades' in ln.lower()
        if insec and re.match(r'^\|\s*\d+\s*\|', ln):
            cells = ln.split('|')
            if len(cells) > 2:
                city = cells[2].strip()
                if city and '[[' not in city and _CITY_UF_RE.match(city):
                    cells[2] = f' [[{city}]] '
                    ln = '|'.join(cells); n += 1
        out.append(ln)
    return '\n'.join(out), n

def normalize_note(content, yaml_data):
    """Aplica correções mecânicas seguras. Retorna (novo_conteudo, [fixes])."""
    fixes = []
    t = content

    # 1) Anti-rastro: remover blocos '## 🔁 Mudanças vs. Rodada N'
    rounds = list(re.finditer(r'^##\s+\U0001F501\s+Mudanças vs\.\s+Rodada.*?(?=^##\s|\Z)',
                              t, re.MULTILINE | re.DOTALL))
    for m in reversed(rounds):
        t = t[:m.start()] + t[m.end():]
    if rounds:
        fixes.append(f"removido(s) {len(rounds)} bloco(s) de histórico de rodada (anti-rastro)")

    # 1b) Omitir 'funcionarios: 0' (campo desconhecido NÃO deve ser 0 — bloqueador) -> auto-fix
    t2 = re.sub(r'^funcionarios:\s*0\s*$\n?', '', t, flags=re.MULTILINE)
    if t2 != t:
        fixes.append("omitido 'funcionarios: 0' (campo desconhecido não vai como 0)")
        t = t2

    # 1c) Remover referência de processo 'nesta rodada/análise/apuração' (cicatriz de processo) -> auto-fix
    t2 = re.sub(r'\s*,?\s*nest[ae]\s+(rodada|an[áa]lise|apura[çc][ãa]o|consulta|sess[ãa]o)\b',
                '', t, flags=re.IGNORECASE)
    if t2 != t:
        fixes.append("removidas cicatrizes de processo ('nesta rodada/análise')")
        t = t2

    # 1d) Wikilink em informação NEGATIVA (R4) -> auto-fix: remover [[ ]] dessas linhas (não bloquear+re-rodar)
    _negv = re.compile(r'\bn[ãa]o\s+(trabalha|atende|fornece|distribui|possui|comercializa|representa|integra|'
                       r'é\s+(filiad|associad)|tem\s+(rela|v[íi]ncul)|consta)\w*\b[^.\n]{0,40}\[\[', re.IGNORECASE)
    _negs = re.compile(r'\bsem\s+(men[çc][ãa]o|rela[çc][ãa]o|filia[çc][ãa]o|v[íi]nculo|presen[çc]a|representa[çc][ãa]o)\b[^.\n]{0,40}\[\[', re.IGNORECASE)
    _negx = re.compile(r'\[\[[^\]]+\]\][^.\n]{0,20}❌|❌[^.\n]{0,40}\[\[')
    nlines, fixed_neg = [], 0
    for line in t.split('\n'):
        if '[[' in line and (_negx.search(line) or _negv.search(line) or _negs.search(line)):
            line = re.sub(r'\[\[([^\]|]+)\]\]', r'\1', line)   # tira o wikilink da linha negativa
            fixed_neg += 1
        nlines.append(line)
    if fixed_neg:
        t = '\n'.join(nlines)
        fixes.append(f"removido wikilink de {fixed_neg} linha(s) de informação negativa (R4)")

    # 1e) AP13 — YAML colável puro: tirar emoji-tags e hedges dos VALORES do YAML (só o frontmatter).
    #     GUARDRAIL: aplica só se o YAML limpo AINDA parseia E mantém as MESMAS chaves (fix não pode piorar).
    _ys = extract_frontmatter(t)[0]
    if _ys:
        _cl, _ch = _ap13_clean_yaml(_ys)
        if _ch:
            try:
                _kb = set(parse_yaml(_ys).keys())
                _ka_obj = parse_yaml(_cl)
                _ka = set(_ka_obj.keys()) if isinstance(_ka_obj, dict) else None
            except Exception:
                _ka = None
            if _ka is not None and _ka == _kb:
                t = t.replace(_ys, _cl, 1)
                fixes.append("AP13: removido emoji/hedge de valores do YAML (YAML colável puro)")

    # 1f) Cidade-UF na tabela de Unidades = presença física (info POSITIVA) -> wikilink (mesmo baixada)
    t2, _nl = _link_unidades_cidades(t)
    if _nl:
        t = t2
        fixes.append(f"wikilink em {_nl} cidade(s) na tabela de Unidades (presença física = info positiva)")

    # 2) Garantir H1 (a partir do YAML) — antes de mover o resumo
    if not re.search(r'^#\s+\S', t, re.MULTILINE):
        nome = yaml_data.get('empresa') or yaml_data.get('razao_social') or 'EMPRESA'
        if isinstance(nome, list):
            nome = nome[0] if nome else 'EMPRESA'
        fe = _fm_end(t)
        t = t[:fe] + f"\n# {nome}\n" + t[fe:]
        fixes.append(f"H1 ausente criado a partir do YAML: '# {nome}'")

    # 3) Resumo executivo no topo, único
    sp = _resumo_spans(t)
    ex = [s for s in sp if s['exec']]
    pl = [s for s in sp if not s['exec']]
    h1 = re.search(r'^#\s+\S.*$', t, re.MULTILINE)
    if not ex and len(pl) == 1 and h1:
        body = pl[0]['body']
        t = _rm_section(t, pl[0]).rstrip('\n') + '\n'
        h1 = re.search(r'^#\s+\S.*$', t, re.MULTILINE)
        t = t[:h1.end()] + f"\n\n{EXE_HDR}\n{body}\n" + t[h1.end():]
        fixes.append("resumo movido para o topo e renomeado para 'Resumo executivo'")
    elif not ex and len(pl) >= 2:
        for s in sorted(pl[1:], key=lambda x: -x['start']):
            t = _rm_section(t, s)
        sp = _resumo_spans(t); pl = [s for s in sp if not s['exec']]
        f = pl[0]
        t = t[:f['start']] + EXE_HDR + t[f['hdr_end']:]
        fixes.append("renomeado resumo do topo e removido resumo de fechamento")
    elif ex and pl:
        if 'Drugovich' in ex[0]['body']:
            for s in sorted(pl, key=lambda x: -x['start']):
                t = _rm_section(t, s)
            fixes.append("removido resumo de fechamento (executivo já cobre relação Drugovich)")
        # senão: mantém ambos; gate reporta 'fundir relação Drugovich' (não auto)

    # 4) Espaçamento: colapsar 3+ quebras
    t2 = re.sub(r'\n{3,}', '\n\n', t)
    if t2 != t:
        fixes.append("espaçamento normalizado")
        t = t2

    return t, fixes

# ============================================================
# FINALIZE — auto-fix + gate determinístico + veredito
# ============================================================
def mode_finalize(note_path_arg, root_path, as_json=False):
    note_path = Path(note_path_arg)
    abs_path = note_path if note_path.is_absolute() else (root_path / note_path)
    content = read_note(root_path, note_path)
    if content is None:
        msg = {"verdict": "ERRO", "arquivo": str(note_path), "erro": "nota não encontrada"}
        print(json.dumps(msg, ensure_ascii=False) if as_json else f"ERRO: nota {note_path} não encontrada.")
        sys.exit(2)

    yaml_str, _ = extract_frontmatter(content)
    yaml_data = parse_yaml(yaml_str)
    new_content, fixes = normalize_note(content, yaml_data)

    if new_content != content:
        save_bak(str(abs_path))
        with open(abs_path, 'w', encoding='utf-8') as f:
            f.write(new_content)
        content = new_content
        yaml_str, _ = extract_frontmatter(content)
        yaml_data = parse_yaml(yaml_str)

    perfil = load_perfil(root_path, yaml_data.get('tipo'))
    by, _ = validate_yaml_rules(yaml_data, yaml_str)
    bg, _ = validate_gate0(content, yaml_data, perfil.get('secoes_obrigatorias'))
    bl, _ = validate_language(content)
    bq, _ = validate_quality_rules(content)
    blockers = by + bg + bl + bq
    id_flags = auditar_identidade(yaml_data, content)   # E5: red-flags de identidade (só sinaliza)
    candidates = build_index_candidates(yaml_data, content)
    score = score_result(blockers, [], candidates[0], content, yaml_data)
    aprovado = (not blockers) and score >= 85

    result = {
        "verdict": "APROVADO" if aprovado else "BLOQUEADO",
        "arquivo": str(note_path),
        "score_estrutural": score,
        "auto_fixes": fixes,
        "bloqueadores": blockers,
        "identidade": id_flags,
        "indice_candidatos": candidates,
    }
    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("=" * 60)
        print(f"FINALIZE: {note_path} | {result['verdict']} | Score: {score}/100")
        if fixes:
            print("\n[AUTO-FIXES APLICADOS]")
            for fx in fixes: print(f"  + {fx}")
        if blockers:
            print("\n[BLOQUEADORES — exigem nova rodada/correção]")
            for b in blockers: print(f"  - {b}")
        if id_flags:
            print("\n[IDENTIDADE — conferir (não bloqueia)]")
            for f in id_flags: print(f"  ⚠ {f}")
        if aprovado:
            print("\n>> APROVADO no gate estrutural. Pronto para --indexar.")
        else:
            print("\n>> BLOQUEADO. Corrigir/pesquisar e rodar --finalize novamente.")
        print("=" * 60)
    sys.exit(0 if aprovado else 2)

# ============================================================
# REGISTRO DE MARCAS + CANONIZAÇÃO (--canonizar) E CONFORMIDADE (--conformidade)
# ============================================================
def load_aliases_reg(root_path):
    """Lê registros/marcas_aliases.json (apelido -> canônico). Tolera ausência/arquivo vazio."""
    for p in (root_path / "registros" / "marcas_aliases.json", root_path / "marcas_aliases.json"):
        try:
            if p.exists():
                return json.loads(p.read_text(encoding="utf-8") or "{}")
        except Exception:
            return {}
    return {}

def registro_integridade(aliases):
    """Detecta problemas no registro de marcas (apelido->canônico):
    - circular: A->B e B->A; - cadeia: A->B e B->C (B ainda seria reescrito); - casing: mesma marca, capitalização divergente.
    Retorna {circular, cadeia, casing}."""
    from collections import defaultdict
    circ = sorted({tuple(sorted((a, b))) for a, b in aliases.items() if a != b and aliases.get(b) == a})
    cadeia = [(a, b, aliases[b]) for a, b in aliases.items() if a != b and b in aliases and aliases[b] != b]
    byl = defaultdict(set)
    for v in aliases.values():
        byl[v.lower()].add(v)
    casing = [sorted(s) for s in byl.values() if len(s) > 1]
    return {"circular": [list(x) for x in circ], "cadeia": cadeia, "casing": casing}

def mode_registro_check(root_path, as_json=False):
    aliases = load_aliases_reg(root_path)
    r = registro_integridade(aliases)
    total = len(r["circular"]) + len(r["cadeia"]) + len(r["casing"])
    if as_json:
        print(json.dumps({"entradas": len(aliases), **r}, indent=2, ensure_ascii=False))
    else:
        print("=" * 60)
        print(f"REGISTRO-CHECK | {len(aliases)} marcas | problemas: {total}")
        for a, b in r["circular"]:
            print(f"  ⟳ CIRCULAR: [[{a}]] <-> [[{b}]] (anulam-se)")
        for a, b, c in r["cadeia"]:
            print(f"  → CADEIA:   [[{a}]] -> [[{b}]] -> [[{c}]] (colapso em 2 saltos)")
        for grp in r["casing"]:
            print(f"  Aa CASING:  {grp} (mesma marca, capitalização divergente)")
        if total == 0:
            print("  registro consistente (sem circular/cadeia/casing)")
        print("=" * 60)
    sys.exit(0 if total == 0 else 2)

def apply_aliases_to_text(content, aliases):
    """Substitui [[apelido]] -> [[canônico]] (corpo + YAML). Retorna (novo, {apelido:canonico} aplicados).
    Seguro: [[KS]] não casa dentro de [[KS Kolbenschmidt]] (tokens com colchetes próprios)."""
    applied = {}
    for ap, canon in (aliases or {}).items():
        if not canon or canon == ap:
            continue
        token = f"[[{ap}]]"
        if token in content:
            content = content.replace(token, f"[[{canon}]]")
            applied[ap] = canon
    return content, applied

def mode_canonizar(target, root_path, as_json=False, apply_batch=False):
    """Aplica o registro de marcas a notas JÁ existentes (SEM LLM, sem regenerar).
    - alvo único '.md' -> aplica (intenção explícita);
    - lote (sem alvo) -> DRY-RUN por padrão; só grava com apply_batch=True (--apply)."""
    aliases = load_aliases_reg(root_path)
    single = bool(target and isinstance(target, str) and target.endswith(".md"))
    if single:
        files = [Path(target) if Path(target).is_absolute() else root_path / target]
        dry = False
    else:
        files = sorted((root_path / "new").glob("*.md"))
        dry = not apply_batch
    results = []
    for f in files:
        if not f.exists():
            continue
        content = f.read_text(encoding="utf-8")
        new, applied = apply_aliases_to_text(content, aliases)
        if applied:
            if not dry:
                save_bak(str(f))
                f.write_text(new, encoding="utf-8")
            results.append({"nota": f.stem, "aplicado": applied})
    if as_json:
        print(json.dumps({"dry_run": dry, "registro_entradas": len(aliases), "notas_varridas": len(files),
                          "notas_alteradas": len(results), "detalhe": results}, indent=2, ensure_ascii=False))
    else:
        modo = "DRY-RUN (nada gravado)" if dry else "APLICADO"
        print("=" * 64)
        print(f"CANONIZAR [{modo}] | registro: {len(aliases)} marcas | varridas: {len(files)} | a alterar: {len(results)}")
        for r in results:
            print(f"  • {r['nota']}: " + ", ".join(f"[[{a}]]→[[{c}]]" for a, c in r["aplicado"].items()))
        if not results:
            print("  (nada a canonizar — tudo já no nome canônico)")
        if dry and results:
            print(f"\n  → {len(results)} nota(s) seriam alteradas. Rode com --apply para confirmar.")
        print("=" * 64)

CONF_TS_HHMMSS = re.compile(r"Nota gerada em\s+([\d/]+)\s+(\d{2}:\d{2}:\d{2})", re.I)
CONF_TS_DATE = re.compile(r"Nota gerada em\s+([\d/]+)", re.I)
FOOTER_SPLIT_RE = re.compile(r'(\n*---\n_Nota gerada em .*?_\s*)$', re.DOTALL)
H2_RE = re.compile(r'^##\s+.*$', re.M)

def _parse_sections(content):
    """(preamble, [(header, body)], footer). footer = bloco '---\\n_Nota gerada_' do fim."""
    foot, main = "", content
    fm = FOOTER_SPLIT_RE.search(content)
    if fm:
        foot, main = fm.group(1), content[:fm.start()]
    heads = list(H2_RE.finditer(main))
    if not heads:
        return main, [], foot
    preamble = main[:heads[0].start()]
    secs = []
    for i, h in enumerate(heads):
        e = heads[i + 1].start() if i + 1 < len(heads) else len(main)
        secs.append((h.group(0).rstrip(), main[h.end():e]))
    return preamble, secs, foot

def _caution_kind(header):
    if re.search(r'Pontos de aten', header): return 'pontos'
    if re.search(r'Diverg[êe]ncia', header): return 'divergencias'
    if re.search(r'Conferir antes', header): return 'selo'
    if '⚠' in header: return 'outro'
    return None

def _section_is_empty(body):
    lines = [l.strip(" -*\t") for l in body.strip().splitlines() if l.strip()]
    if not lines:
        return True
    return all(re.search(r'nenhum|sem diverg|não identificad|não há|n/?a$', l, re.I) for l in lines)

def note_conformidade(content, aliases):
    """Diagnóstico de conformidade de UMA nota (somente-leitura). O timestamp é o juiz do formato.
    Regra de cautela: 'Pontos de atenção' SEMPRE (1×); 'Conferir antes de promover' é descontinuado;
    'Divergências identificadas' só vale se tiver conteúdo (vazia = remover)."""
    issues = []
    m = CONF_TS_HHMMSS.search(content)
    if m:
        formato, ts = "novo", f"{m.group(1)} {m.group(2)}"
    elif CONF_TS_DATE.search(content):
        formato, ts = "antigo", CONF_TS_DATE.search(content).group(1)
        issues.append("rodapé sem HH:MM:SS (formato antigo)")
    else:
        formato, ts = "sem_rodape", "-"
        issues.append("sem rodapé de proveniência")
    _, secs, _ = _parse_sections(content)
    kinds = [_caution_kind(h) for h, _ in secs]
    n_pontos = sum(1 for k in kinds if k == 'pontos')
    n_selo = sum(1 for k in kinds if k == 'selo')
    div_vazias = sum(1 for (h, b), k in zip(secs, kinds) if k == 'divergencias' and _section_is_empty(b))
    if n_selo:
        issues.append("seção 'Conferir antes de promover' descontinuada (fundir em Pontos de atenção)")
    if n_pontos == 0:
        issues.append("falta '## ⚠️ Pontos de atenção'")
    elif n_pontos > 1:
        issues.append(f"{n_pontos}× 'Pontos de atenção' (duplicado)")
    if div_vazias:
        issues.append("'Divergências identificadas' vazia (remover)")
    nao_canon = [f"[[{ap}]]→[[{c}]]" for ap, c in (aliases or {}).items()
                 if c and c != ap and f"[[{ap}]]" in content]
    if nao_canon:
        issues.append("marcas não canônicas: " + ", ".join(nao_canon))
    return {"formato": formato, "timestamp": ts, "secoes_alerta": sum(1 for k in kinds if k),
            "tem_pontos_atencao": n_pontos >= 1, "marcas_nao_canon": nao_canon, "issues": issues}

def merge_caution_sections(content):
    """Funde a cautela numa única '## ⚠️ Pontos de atenção':
    - 'Conferir antes de promover' (selo) e 'Pontos de atenção' duplicados -> fundidos (dedup linha exata);
    - 'Divergências identificadas' VAZIA -> removida; COM conteúdo -> preservada (R16);
    - demais seções intactas. Só age se houver selo, Pontos duplicado ou Divergências vazia."""
    preamble, secs, foot = _parse_sections(content)
    if not secs:
        return content, {"changed": False}
    kinds = [_caution_kind(h) for h, _ in secs]
    n_selo = sum(1 for k in kinds if k == 'selo')
    n_pontos = sum(1 for k in kinds if k == 'pontos')
    n_emptydiv = sum(1 for (h, b), k in zip(secs, kinds) if k == 'divergencias' and _section_is_empty(b))
    if n_selo == 0 and n_pontos <= 1 and n_emptydiv == 0:
        return content, {"changed": False}
    merged, seen = [], set()
    for (h, b), k in zip(secs, kinds):
        if k in ('pontos', 'selo'):
            for ln in b.splitlines():
                key = ln.strip()
                if not key or key in seen:
                    continue
                seen.add(key); merged.append(ln.rstrip())
    info = {"selo_fundidos": n_selo, "pontos_extras_fundidos": max(0, n_pontos - 1),
            "divergencias_vazias_removidas": 0, "changed": False}
    pieces, emitted = [preamble.strip()], False
    for (h, b), k in zip(secs, kinds):
        if k in ('pontos', 'selo'):
            if not emitted:
                body = "\n".join(merged) if merged else "- Nenhum vínculo frágil identificado."
                pieces.append("## ⚠️ Pontos de atenção\n\n" + body)
                emitted = True
        elif k == 'divergencias' and _section_is_empty(b):
            info["divergencias_vazias_removidas"] += 1
        else:
            bs = b.strip("\n")
            pieces.append(h + ("\n\n" + bs if bs.strip() else ""))
    new_main = re.sub(r'\n{3,}', '\n\n', "\n\n".join(p for p in pieces if p.strip())).rstrip()
    new_content = new_main + ("\n\n" + foot.strip() + "\n" if foot.strip() else "\n")
    info["changed"] = new_content.strip() != content.strip()
    return new_content, info

def mode_merge_cautelas(target, root_path, as_json=False):
    """Funde seções ⚠️ duplicadas nas notas existentes (com .bak, sem regenerar)."""
    if target and isinstance(target, str) and target.endswith(".md"):
        files = [Path(target) if Path(target).is_absolute() else root_path / target]
    else:
        files = sorted((root_path / "new").glob("*.md"))
    results = []
    for f in files:
        if not f.exists():
            continue
        new, info = merge_caution_sections(f.read_text(encoding="utf-8"))
        if info.get("changed"):
            save_bak(str(f))
            f.write_text(new, encoding="utf-8")
            results.append({"nota": f.stem, **{k: v for k, v in info.items() if k != "changed"}})
    if as_json:
        print(json.dumps({"varridas": len(files), "alteradas": len(results), "detalhe": results}, indent=2, ensure_ascii=False))
    else:
        print("=" * 64)
        print(f"MERGE-CAUTELAS | varridas: {len(files)} | alteradas: {len(results)}")
        for r in results:
            print(f"  • {r['nota']}: selo_fundidos={r['selo_fundidos']} "
                  f"pontos_extras={r['pontos_extras_fundidos']} div_vazias_removidas={r['divergencias_vazias_removidas']}")
        if not results:
            print("  (nada a fundir)")
        print("=" * 64)

def mode_conformidade(root_path, as_json=False):
    aliases = load_aliases_reg(root_path)
    files = sorted((root_path / "new").glob("*.md"))
    rep, counts, n_issues = [], {"novo": 0, "antigo": 0, "sem_rodape": 0}, 0
    for f in files:
        d = note_conformidade(f.read_text(encoding="utf-8"), aliases)
        counts[d["formato"]] = counts.get(d["formato"], 0) + 1
        if d["issues"]:
            n_issues += 1
        rep.append({"nota": f.stem, **d})
    if as_json:
        print(json.dumps({"total": len(files), "por_formato": counts,
                          "com_pendencia": n_issues, "notas": rep}, indent=2, ensure_ascii=False))
    else:
        print("=" * 72)
        print(f"CONFORMIDADE | {len(files)} notas em new/ | "
              f"novo={counts['novo']} antigo={counts['antigo']} sem_rodapé={counts['sem_rodape']} "
              f"| com pendência={n_issues}")
        print("-" * 72)
        for r in rep:
            if r["issues"]:
                print(f"  ⚠ {r['nota']} [{r['formato']}]: " + "; ".join(r["issues"]))
        print("-" * 72)
        print(f"OK (sem pendência, formato novo): "
              f"{sum(1 for r in rep if not r['issues'] and r['formato'] == 'novo')}")
        print("=" * 72)

def main():
    parser = argparse.ArgumentParser(description="Validador e Indexador OSINT")
    parser.add_argument("--root", help="Caminho raiz do projeto")
    parser.add_argument("--empresa", help="Nome da empresa para validar")
    parser.add_argument("--fila", help="Caminho do arquivo fila_cnpjs.xlsx")
    parser.add_argument("--indexar", help="Caminho da nota .md para indexar")
    parser.add_argument("--finalize", help="Caminho da nota .md: auto-corrige + valida gate + veredito (exit 0=APROVADO, 2=BLOQUEADO)")
    parser.add_argument("--canonizar", nargs="?", const="__new__",
                        help="Aplica registros/marcas_aliases.json a notas existentes (sem arg = todas em new/; ou caminho .md). Sem LLM.")
    parser.add_argument("--conformidade", action="store_true",
                        help="Relatório de conformidade das notas em new/ (formato pelo timestamp, cautela única, marcas canônicas)")
    parser.add_argument("--merge-cautelas", nargs="?", const="__new__", dest="merge_cautelas",
                        help="Funde seções ⚠️ duplicadas (selo->Pontos de atenção; remove Divergências vazias). Sem arg = todas em new/; ou caminho .md.")
    parser.add_argument("--apply", action="store_true",
                        help="Confirma a gravação no --canonizar em lote (sem isto, lote é dry-run)")
    parser.add_argument("--registro-check", action="store_true", dest="registro_check",
                        help="Checa integridade do registro de marcas (circular/cadeia/casing); exit 0=ok, 2=problemas")
    parser.add_argument("--json", action="store_true", help="Saída em JSON")
    parser.add_argument("--quiet", action="store_true", help="Modo silencioso")

    args = parser.parse_args()
    root_path = resolve_root(args.root)

    if args.canonizar is not None:
        mode_canonizar(None if args.canonizar == "__new__" else args.canonizar, root_path,
                       as_json=args.json, apply_batch=args.apply)
        return

    if args.conformidade:
        mode_conformidade(root_path, as_json=args.json)
        return

    if args.registro_check:
        mode_registro_check(root_path, as_json=args.json)
        return

    if args.merge_cautelas is not None:
        mode_merge_cautelas(None if args.merge_cautelas == "__new__" else args.merge_cautelas, root_path, as_json=args.json)
        return

    if args.finalize:
        mode_finalize(args.finalize, root_path, as_json=args.json)
        return
    
    if args.fila:
        mode_fila(args.fila, root_path)
        return

    if args.indexar:
        mode_indexar(args.indexar, root_path)
        return

    # Default Validation Mode
    rows = load_control_csv(root_path)
    target_row = None
    if args.empresa:
        for r in rows:
            if r.get('empresa') == args.empresa: target_row = r
    else:
        for r in rows:
            if r.get('status') == 'pronta_para_codex':
                target_row = r
                break
    
    if not target_row:
        # If not in CSV, try searching directly in new/
        if args.empresa:
            potential_file = root_path / "new" / f"{args.empresa}.md"
            if potential_file.exists():
                target_row = {'empresa': args.empresa, 'arquivo_atual': f"new/{args.empresa}.md"}
        
    if not target_row:
        print("Nenhum alvo encontrado para validação.")
        return

    content = read_note(root_path, target_row['arquivo_atual'])
    yaml_str, _ = extract_frontmatter(content)
    yaml_data = parse_yaml(yaml_str)
    bloq_y, al_y = validate_yaml_rules(yaml_data, yaml_str)
    bloq_g, al_g = validate_gate0(content, yaml_data)
    
    bloqueadores = bloq_y + bloq_g
    alertas = al_y + al_g
    candidates = build_index_candidates(yaml_data, content)
    score = score_result(bloqueadores, alertas, candidates[0], content, yaml_data)
    
    result = {
        "empresa": target_row['empresa'], "arquivo": target_row['arquivo_atual'],
        "score_estrutural": score, "bloqueadores": bloqueadores, "alertas": alertas,
        "indice_candidatos": candidates
    }
    
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("="*60)
        print(f"VALIDAÇÃO: {result['empresa']} | Score: {score}/100")
        if bloqueadores:
            print("\n[BLOQUEADORES]")
            for b in bloqueadores: print(f"  - {b}")
        if alertas:
            print("\n[ALERTAS]")
            for a in alertas: print(f"  - {a}")
        print("\n[UNIDADES]")
        for c in candidates: print(f"  - {c['CNPJ']} | {c['Cidade']}-{c['UF']}")
        print("="*60)

if __name__ == "__main__":
    main()
