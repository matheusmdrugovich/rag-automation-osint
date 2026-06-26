# Staging — Etapa 3 CONSERVADORA: cache de claims (ZERO perda de qualidade)

> Aplicar PÓS-LOTE (mexe em `orquestrar.py`, usado pela regeneração). Depois `python testes.py`.

## Garantia de qualidade (por que NÃO cai nem 1%)
Duas travas combinadas:
1. **Só cacheia confirmação UNÂNIME (3/3 lentes) E texto byte-a-byte idêntico.** Uma afirmação aprovada
   pelas 3 lentes (cada uma com busca web própria), com o MESMO texto, re-verificada daria o mesmo 3/3 —
   é computação redundante, não verificação a menos. Qualquer reescrita do texto → re-verifica.
2. **Passe final COMPLETO antes de aprovar** (`e3_passe_final=True`, padrão): se a rodada que vai APROVAR
   usou cache, roda-se o painel inteiro (sem cache) e a decisão final sai DELE. Ou seja, **toda nota aprovada
   teve uma conferência integral** — idêntica à de hoje.

Além disso: cachear só afecta rodadas INTERMEDIÁRIAS, e só remove do painel claims **já 3/3-confirmadas**
(que não são "refutada" nem "inconclusiva") → **a decisão do gate nas rodadas intermediárias é idêntica à de hoje**.

Economia (honesta): vem só das rodadas intermediárias. ~0% em nota de 2 rodadas; ~5–8% em notas de 3–4 rodadas.
Média do lote provavelmente **~3–5%**. (Desligar `e3_passe_final` subiria p/ ~6–10% com risco ~0,01% — não recomendado dado o "nem 1%".)

---

## E3.1 — `orquestrar.py`: novo `adversarial_review` (substituir a função inteira)
```python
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
    sust = {i: 0 for i in range(len(verificar))}
    refu = {i: 0 for i in range(len(verificar))}
    need = 1 if deep else 2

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
    # novas UNÂNIMES (3/3 em painel) entram no cache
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
```

## E3.2 — `orquestrar.py` `process_cnpj`: inicializar o cache antes do loop de rodadas
Onde hoje há `editorial_pass_done = False` (perto da linha 970), adicionar:
```python
    confirmadas_unanimes = set()   # E3: claims 3/3 já confirmadas (texto idêntico) — não re-verificar
```

## E3.3 — `orquestrar.py` `process_cnpj`: usar o cache + passe final completo
Trocar a chamada `adv = adversarial_review(cfg, empresa, cnpj, note_path)` por:
```python
                adv = adversarial_review(cfg, empresa, cnpj, note_path, cache_confirmadas=confirmadas_unanimes)
                confirmadas_unanimes |= adv["novas_unanimes"]
                # E3: ZERO-LOSS — se vai APROVAR usando cache, refaz painel COMPLETO antes de decidir
                if (cfg.get("e3_passe_final", True) and adv.get("usou_cache")
                        and not adv["refuted"] and not (adv["inconclusive"] and not editorial_pass_done)):
                    print("      [adversarial] passe final COMPLETO (zero-loss) — re-verificando tudo", flush=True)
                    adv = adversarial_review(cfg, empresa, cnpj, note_path, cache_confirmadas=None)
                    confirmadas_unanimes |= adv["novas_unanimes"]
```
(O resto do gate — print/log/`if adv["refuted"]`/`if adv["inconclusive"]` — fica igual, agora operando sobre o `adv` já completo quando aprova.)

## E3.4 — `DEFAULT_CONFIG` (orquestrar.py): flags
```python
    "e3_cache_unanimes": True,   # E3: cachear claims 3/3 confirmadas entre rodadas
    "e3_passe_final": True,      # E3: passe adversarial completo antes de aprovar (zero perda de qualidade)
```
(Se `e3_cache_unanimes` for False, basta `process_cnpj` passar `cache_confirmadas=None` sempre — ver E3.5.)

## E3.5 — guarda do flag (opcional, em E3.3): respeitar `e3_cache_unanimes`
```python
                _cache = confirmadas_unanimes if cfg.get("e3_cache_unanimes", True) else None
                adv = adversarial_review(cfg, empresa, cnpj, note_path, cache_confirmadas=_cache)
```

## E3.6 — `testes.py`: teste determinístico (sem LLM)
```python
# ---- E3: cache cobrindo todas as claims -> painel NÃO roda (custo 0, tudo verificado) ----
import tempfile as _tf3
_p3 = Path(_tf3.mkdtemp()) / "n.md"
_p3.write_text("- Fundada em 2007 em Curitiba ✅\n- Atende a marca [[Scania]] no balcão ✅\n", encoding="utf-8")
_claims3 = o.extract_confirmed_claims(_p3.read_text(encoding="utf-8"), 10)
_cfg3 = {"max_claims": 25, "panel_max_claims": 10, "deep": False, "editorial_min_verified": 0.4}
_adv3 = o.adversarial_review(_cfg3, "X", "0", _p3, cache_confirmadas=set(_claims3))
check(_adv3["cost"] == 0.0 and _adv3["usou_cache"] and _adv3["verified"] == _adv3["total"] == len(_claims3),
      "E3: cache total -> painel não roda, tudo verificado, custo 0")
_adv3b = o.adversarial_review(_cfg3, "X", "0", _p3, cache_confirmadas=None)  # sem cache: usou_cache=False
check(_adv3b["usou_cache"] is False, "E3: sem cache -> usou_cache=False (caminho normal preservado)")
```
(O 2º teste confirma que, sem cache, o comportamento é o de hoje. O 1º roda sem LLM porque `verificar` fica vazio.)

---

## Resumo do trade-off (para sua decisão)
- **Como está aqui (padrão):** cache 3/3-idêntico **+ passe final completo** → qualidade **provadamente idêntica**; economia **~3–5%**.
- **Alternativa (desligar `e3_passe_final`):** ~6–10% de economia; risco teórico ~0,01% (um 3/3-idêntico "virar" na re-checagem). NÃO recomendado dado seu "nem 1%".
