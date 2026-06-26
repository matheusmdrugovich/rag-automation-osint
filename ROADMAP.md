# ROADMAP — Evolução da automação OSINT (decidido 2026-06-24)

> **STATUS: 5/5 ETAPAS CONCLUÍDAS em 2026-06-24** (16/16 testes em `testes.py` passando). Sem dificuldades bloqueantes.

Plano de 5 etapas, **executar nesta ordem**. Decisões travadas com o usuário.
> Registrar dificuldades à medida que surgirem (pedido do usuário).

## Resumo do que ficou implementado
- E1 ✅ `revise_note()` (patch incremental, preserva o resto) — round 1 compõe, round >1 edita.
- E2 ✅ guarda de identidade nome+cidade (frentes+síntese) + `registros/homonimos_empresas.json` + `homonimo_warning()`; `marcas_aliases.json` movido p/ `registros/`.
- E3 ✅ selo de risco + gate semântico (refutada=corrige; inconclusiva=1 passe→🟡, depois aceita; piso numérico aposentado). **Revisão 2026-06-24:** selo CONSOLIDADO em `## ⚠️ Pontos de atenção` (seção única de cautela; a seção separada "Conferir antes de promover" foi descontinuada p/ não poluir/duplicar).
- E4 ✅ relatório por run (`.osint_runtime/reports/run_*.md`) + `testes.py` (mini-suite de regressão).
- E5 ✅ `perfis/<tipo>.json` (loader no validador via `tipo`) + ênfase por tipo na síntese + **engine fallback** (`engines: [...]`, `_engine_cmd`/`_invoke_one`).

## Decisões soberanas (não reabrir)
- **NÃO** fazer consulta de CNPJ via API neste momento. Identidade verifica-se por **nome + cidade-UF + (visão p/ casos difíceis)** — o "teste do estagiário".
- **85% de piso editorial ≈ 90%** para notas de 10 claims (`0,85×10=8,5→≥9`). NÃO resolver o grind mexendo no número — resolver pela **semântica** (ver etapa 3).

## Etapa 1 — Edição incremental + edit-in-place  [base de tudo, corta custo]
- A cada rodada de reforço, **corrigir o ARQUIVO existente (patch)**, não deletar/regenerar do zero.
- Motivo: a regeneração total reintroduz problemas e **perde conteúdo apurado** (a Compeças refeita perdeu Bosch/Wega/DAF).
- Onde: `orquestrar.py` (loop de `process_cnpj` / `synthesize`).

## Etapa 2 — Guarda de identidade (sem API) + registro de homônimos
- Antes de atribuir CNPJ/domínio/entidade ao alvo: **nome tem que bater de verdade** (`JC Diesel`≠`VS Diesel`; `Compeças`≠`Compeças Multimarca`) **E** **cidade-UF tem que bater** (`Compeças BA`≠site `MT`). Divergência = homônimo, descarta.
- Passo de verificação (LLM barato, sem API) + **visão** (logo/estilo) p/ casos difíceis.
- `registros/homonimos_empresas.json` (empresa→entidades distintas: cnpj/cidade/domínio) + mover `marcas_aliases.json` p/ `registros/`. Cresce sozinho.

## Etapa 3 — Selo de risco (REGRA no template) + gate editorial semântico
- Template: seção de cautela ÚNICA `## ⚠️ Pontos de atenção` reúne riscos + vínculos fracos a revisar antes de promover (domínio secundário não verificado, marca 🟡/inferida, homônimo por perto, claim pouco confirmada). (Antes era uma seção separada "Conferir antes de promover"; consolidada em 2026-06-24.)
- Gate adversarial: **refutada = corrige (obrigatório); inconclusiva = rebaixa para 🟡 e passa.** Fim do loop, rigor no que importa.

## Etapa 4 — Resumo por execução + mini-suite de testes de regressão
- Relatório por run (custo, rodadas, o que disparou: visão/canon/gap-hunt/identidade, o que foi flagado).
- Mini-suite: notas-amostra → comportamento esperado do gate (trava regressões como os loops `funcionarios:0`/`nesta rodada`/529).

## Etapa 5 — Perfis de validação por categoria + engine fallback
- `perfis/_base.json` + `perfis/<tipo>.json` (autopecas, oficina, concessionaria, transportadora, frotista, montadora, fabricante, grupo_compra). Validador carrega por campo `tipo`; síntese adapta o prompt.
- Docs engine-agnósticas; reativar motor **Antigravity (`agy.exe`)**; config `engines: [claude, agy]` com **ordem de fallback** (não parar o sistema na falha/limite de um motor).

## Já feito antes desta lista (contexto)
Gate alinhado, índice lê YAML, `--finalize`, orquestrador autônomo (fan-out 6 frentes), visão condicional p/ logos, canonicalização de marcas, retry de frente/síntese, 529→retry transitório, parada graciosa em limite real, anti-homônimo de domínio (R26), timestamp HH:MM:SS no rodapé, status `refeito`.
