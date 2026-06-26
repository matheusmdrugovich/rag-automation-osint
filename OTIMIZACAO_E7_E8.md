# Staging — Etapas 7 e 8 (prontas para aplicar PÓS-LOTE)

> Não aplicar enquanto a regeneração de notas estiver rodando (E8 altera o prompt vivo do `orquestrar.py`).
> Este arquivo guarda o diff EXATO; aplicar verbatim quando o lote fechar, depois rodar `python testes.py`.

---

## Etapa 7 — Trava de segurança no `--canonizar` (arquivo: `validar_nota_osint.py`)

### 7.1 Substituir a função `mode_canonizar` por:
```python
def mode_canonizar(target, root_path, as_json=False, apply_batch=False):
    """Aplica o registro de marcas a notas existentes (SEM LLM).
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
        print(json.dumps({"dry_run": dry, "registro_entradas": len(aliases),
                          "notas_varridas": len(files), "notas_alteradas": len(results),
                          "detalhe": results}, indent=2, ensure_ascii=False))
    else:
        modo = "DRY-RUN (nada gravado)" if dry else "APLICADO"
        print("=" * 64)
        print(f"CANONIZAR [{modo}] | registro: {len(aliases)} | varridas: {len(files)} | a alterar: {len(results)}")
        for r in results:
            print(f"  • {r['nota']}: " + ", ".join(f"[[{a}]]→[[{c}]]" for a, c in r["aplicado"].items()))
        if not results:
            print("  (nada a canonizar)")
        if dry and results:
            print(f"\n  → {len(results)} nota(s) seriam alteradas. Rode com --apply para confirmar.")
        print("=" * 64)
```

### 7.2 No `main()`, adicionar o argumento `--apply` (junto dos outros):
```python
    parser.add_argument("--apply", action="store_true",
                        help="Confirma a gravação no --canonizar em lote (sem isto, lote é dry-run)")
```

### 7.3 No dispatch, passar `apply_batch`:
```python
    if args.canonizar is not None:
        mode_canonizar(None if args.canonizar == "__new__" else args.canonizar, root_path,
                       as_json=args.json, apply_batch=args.apply)
        return
```

### 7.4 Testes (`testes.py`, antes do print final):
```python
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
```

Risco: ~zero (modo isolado; não toca no caminho --finalize).

---

## Etapa 8 — Prompt de canon segue a `POLITICA_MARCAS.md` (arquivo: `orquestrar.py`)

### 8.1 Extrair o prompt para função testável (nova função, perto de `canonicalize_brands`):
```python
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
```

### 8.2 Em `canonicalize_brands`, trocar a string inline pela função:
```python
        r = invoke_agent(cfg, _canon_prompt(numbered),
            "WebSearch WebFetch", cfg.get("vision_budget_usd", 0.70), 240,
            trigger="Verifique na web e responda só o JSON.")
```
(o resto de `canonicalize_brands` — parsing do JSON, gravação no registro — fica igual.)

### 8.3 Teste (`testes.py`):
```python
# ---- E8: prompt de canon embute a política de marcas ----
_cp = o._canon_prompt("1. Philips\n2. IVA")
check("Koninklijke" in _cp and "IVA Autopeças" in _cp and "razão social" in _cp.lower(),
      "E8: prompt de canon contém as regras da política")
```

Risco: baixo (só marca DESCONHECIDA; conhecidas já estão no registro). Ganho: mata a classe Philips/Autopoli na origem.

---

## Ordem de aplicação pós-lote
1. Confirmar que o lote dos 7 terminou (`--conformidade`).
2. Aplicar 7.1–7.4, rodar `testes.py`.
3. Aplicar 8.1–8.3, rodar `testes.py`.
4. Commit/registro no ROADMAP.
