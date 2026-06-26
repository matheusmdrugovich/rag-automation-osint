# Staging — Etapa 1: Validação de CNPJ (pronta para aplicar PÓS-LOTE)

> Aplicar quando a regeneração de notas parar (mexe em `orquestrar.py` e `validar_nota_osint.py`, usados pelo lote).
> Depois rodar `python testes.py`. Escopo desta E1: **gate de entrada** (não desperdiçar 6 frentes em CNPJ inválido).
> Higiene de índice (descartar CNPJ inválido dentro de `build_index_candidates`) fica como **E1b** (micro-adendo futuro).

## Princípio
`valida_cnpj` checa os **dígitos verificadores** (14 dígitos internamente válidos). **NÃO** é consulta de existência
(sem API) — só barra CNPJ malformado/inventado antes de gastar pesquisa.

---

## E1.1 — `validar_nota_osint.py`: adicionar a função (perto de `build_index_candidates`)
```python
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
```

## E1.2 — `orquestrar.py`: mesma função (cópia, mantida em sincronia) + gate no `process_cnpj`
Adicionar a função perto do topo (após os imports), com comentário de sincronia:
```python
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
```
> (Cópia em vez de import: os dois são scripts standalone rodados de cwds diferentes; duplicar 8 linhas estáveis é mais robusto que acoplar via import. O teste E1.4 garante que continuam idênticos.)

No início de `process_cnpj` (logo após `note_path = ...`):
```python
    # E1: CNPJ inválido (dígitos verificadores) -> não desperdiça 6 frentes
    if cnpj and re.search(r'\d', cnpj) and not valida_cnpj(cnpj):
        print(f"  [cnpj] '{cnpj}' inválido (dígitos verificadores) — não processado.", flush=True)
        return {"status": "cnpj_invalido", "note": str(note_path), "rounds": 0,
                "score": None, "editorial_score": None, "cost": 0.0,
                "blockers": ["CNPJ inválido (dígitos verificadores)"]}
```

## E1.3 — `orquestrar.py`: no loop da fila, tratar o novo status (evita retry infinito)
Na cadeia `if r["status"] == "indexado": ... elif "travado": ...`, adicionar:
```python
        elif r["status"] == "cnpj_invalido":
            update_queue(xlsx, row_idx, situacao="erro", obs="CNPJ inválido (dígitos verificadores)")
```

## E1.4 — `testes.py`: testes
```python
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
```

## Ordem de aplicação pós-lote
1. E1.1 (validador) + E1.2/E1.3 (orquestrador) + E1.4 (testes).
2. `python testes.py` (esperado: 43 + 6 = ~49 ok).
3. Smoke: `python orquestrar.py --once 00000000000000 --hint Teste` → deve imprimir "[cnpj] inválido — não processado" e sair sem gastar frentes.
