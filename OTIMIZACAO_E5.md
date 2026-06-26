# Staging — Etapa 5: Guard de identidade (anti-homônimo, determinístico, SÓ SINALIZA)

> Aplicar PÓS-LOTE. Depois `python testes.py`. Escopo v1: matcher nome+cidade reutilizável + auditor de
> CNPJ de raiz diferente, **sinalizando** no `--finalize` (nunca descarta dado — flag para revisão humana).
> Integração mais funda no orquestrador (comparar candidatos durante a pesquisa) fica como **E5b**.

## Princípio
- **LLM extrai** nome/cidade/CNPJ; **Python decide** o match (determinístico, auditável).
- **Cidade-UF é o fator decisivo** para homônimo: nome parecido + cidade diferente = suspeita.
- Resultado é **aviso** (vai para o operador / Pontos de atenção), nunca remoção automática.

---

## E5.1 — `validar_nota_osint.py`: import + helpers (perto do topo, após os imports)
```python
import unicodedata
```
```python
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
    Cidade-UF decide: nome parecido + cidade diferente = HOMÔNIMO."""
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
```

## E5.2 — `validar_nota_osint.py` `mode_finalize`: sinalizar identidade (NÃO bloqueia)
Logo após `blockers = by + bg + bl + bq` (antes do `result = {...}`):
```python
    id_flags = auditar_identidade(yaml_data, content)
```
No dicionário `result`, adicionar a chave:
```python
        "identidade": id_flags,
```
No bloco de print (não-JSON), antes do `print("=" * 60)` final:
```python
        if id_flags:
            print("\n[IDENTIDADE — conferir (não bloqueia)]")
            for f in id_flags:
                print(f"  ⚠ {f}")
```

## E5.3 — `testes.py`: testes
```python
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
# auditar_identidade: flag de raiz diferente
_f5 = v.auditar_identidade({"cnpj_raiz": "08952502"},
        "Matriz 08.952.502/0001-24 e filial 08.952.502/0002-05; sócio também em 03.785.046/0001-51.")
check(any("03.785.046" in f for f in _f5) and all("08.952.502" not in f for f in _f5),
      "E5: flag de CNPJ de raiz diferente (ignora os do alvo)")
```

---

## Notas de qualidade / risco
- **Só sinaliza** — nenhum dado é removido automaticamente. Falso-positivo = um aviso a mais; falso-negativo = volta ao estado de hoje. Zero risco de perder informação.
- `mesma_empresa` é conservador: exige contenção de nome ≥ 0,6 E usa cidade como desempate. Os 4 casos-canônicos da nossa jornada (JC/VS, Compeças, DB Truck razão social, Ideal homônimo) passam.
- **E5b (futuro):** usar `mesma_empresa` DENTRO do orquestrador para validar atribuições durante a pesquisa (frente F2/síntese), e gravar os flags direto na seção "Pontos de atenção".
