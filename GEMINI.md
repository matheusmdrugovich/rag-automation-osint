# GEMINI.md - A Bíblia OSINT do Aftermarket Pesado

Este documento é a fonte soberana de regras e procedimentos para a automação OSINT do vault de inteligência comercial Drugovich. Todas as instruções contidas aqui anulam e substituem versões conflitantes em outros arquivos.

---

## 🚀 Visão Geral e Arquitetura

O projeto utiliza uma **Arquitetura Gemini Unificada**:
- **Agente Único (Gemini CLI):** Responsável por toda a inteligência — pesquisa OSINT, redação de notas, revisão editorial e alimentação de dados.
- **Validador Determinístico (Python):** O script `validar_nota_osint.py` atua como a régua técnica, garantindo integridade estrutural, conformidade YAML e prontidão para o índice.
- **Interface de Entrada:** A `fila_cnpjs.xlsx` é a única porta de entrada para novos alvos.

---

## ⚠️ Regras de Ouro (Soberanas)

### 1. Escopo de Escrita (RESTRITO)
O Gemini CLI escreve APENAS em:
  (a) a pasta `new/` — onde a nota `.md` gerada é salva (sempre);
  (b) os arquivos CSV de dados na raiz (`indice-notas.csv`);
  (c) arquivos temporários.
É **PROIBIDO** criar, editar, mover ou renomear qualquer arquivo dentro das pastas de segmento da raiz (`Concessionários/`, `Distribuidores de Peças/`, `Autopeças/`, `Transportadoras/`, `Oficinas/`, `Associações/`, etc.) — são **SOMENTE-LEITURA**. A nota final fica em `new/`; QUEM MOVE para a pasta definitiva é o ser humano, após revisão. Leitura de qualquer pasta é permitida.

### 2. Anti-Rastro (Nota Limpa)
É **estritamente proibido** manter o histórico de rodadas (ex: `## 🔁 Mudanças vs. Rodada N-1`) na versão final da nota.
- O histórico é efêmero e deve ser removido ou compactado em um único parágrafo: `## 🔁 Hipóteses descartadas`.
- Cicatrizes como `(R1)`, `(R2)` ou "atualizado na rodada X" devem ser eliminadas durante a revisão.

### 3. Critério de Parada (Gate Duplo)
Uma tarefa por CNPJ só é considerada concluída quando atinge o **Gate Duplo**:
1.  **Gate Estrutural (Python):** `validar_nota_osint.py --finalize` retorna **APROVADO** (exit 0): Score >= 85 e **ZERO** bloqueadores duros. Este passo AUTO-CORRIGE o mecânico e é OBRIGATÓRIO antes de salvar/indexar.
2.  **Gate Editorial (adversarial com busca):** Painel de 3 céticos (lentes cadastral / digital-comercial / mercado) que **OBRIGATORIAMENTE executam busca web independente** para verificar as afirmações `✅`. Cada afirmação vira: **confirmada** (fonte externa achada por ≥2 céticos), **refutada** (≥2 acham contra-evidência) ou **inconclusiva** (buscaram e nada). Aprovação exige **zero refutadas E ≥90% confirmadas independentemente** (piso editorial = 90) — senão bloqueia e dispara nova rodada (reforçar fontes citáveis OU rebaixar as `✅` não confirmáveis para `🟡`). Score editorial = % de `✅` confirmadas. Substitui a auto-nota. (`orquestrar.py`; `--deep` = 1 cético por afirmação, todas.)

### Regra de promoção: MERGE, nunca sobrescrever
Ao mover uma nota de `new/` para o vault, se já existir nota homônima com **dado humano** (CRM/relacionamento, fotos `![[...]]`, "primeiro contato", anotações manuais), é **OBRIGATÓRIO fazer merge** preservando esse dado — NUNCA sobrescrever. O orquestrador detecta a colisão e marca na fila `⚠️ FAZER MERGE`.

*Limite de segurança:* Máximo de **7 rodadas** automáticas (inclui rodadas de **reforço** para resolver dúvidas/dubiedades e assunções sem certeza). Se não fechar, marcar como `travado` na fila.

---

## 🔄 Ciclo Operacional por CNPJ

Para cada linha marcada como `novo` ou `em_andamento` na `fila_cnpjs.xlsx`:

1.  **Triagem:** Validar se o CNPJ já existe no `indice-notas.csv`.
2.  **Pesquisa OSINT:** Buscar dados cadastrais, presença digital, e-commerce, marcas e histórico.
3.  **Escrita (Padrão-Diamante v3.0):** Gerar/Atualizar a nota em `new/` com YAML de 30+ campos e corpo rico com wikilinks `[[...]]`.
4.  **Gate Determinístico (`--finalize`):** Rodar `python validar_nota_osint.py --finalize "new/<Nota>.md"`. O script **auto-corrige** o mecânico (resumo→topo, H1 ausente, espaçamento, anti-rastro) e valida os **bloqueadores duros** (seções obrigatórias por emoji/keyword, regras YAML, idioma pt-BR). **Exit 0 = APROVADO; exit 2 = BLOQUEADO.** Use `--json` para consumo programático.
5.  **Ajuste Inteligente:** Se **BLOQUEADO**, corrigir/pesquisar APENAS os bloqueadores reportados (os auto-fixes já foram aplicados) e repetir o passo 4. **NUNCA** indexar com exit 2.
6.  **Revisão Editorial (Etapa 8):** Com o gate estrutural APROVADO, auto-avaliar a nota (>= 9.0).
7.  **Indexação:** Com Gate Duplo OK, rodar `python validar_nota_osint.py --indexar "new/<Nota>.md"`.
8.  **Finalização:** deixar a nota em `new/`, atualizar o status na fila para `indexado` e apenas INDICAR a pasta de destino sugerida (sem mover). O humano move manualmente.

---

## 📚 Leitura Obrigatória
O GEMINI.md apenas resume o fluxo. As regras detalhadas continuam valendo integralmente e devem ser consultadas nestes arquivos:
- **`prompt_padrao_diamante_v3_0.md`** -> 15 anti-padrões (AP1-AP15), linguagem cautelosa (7 níveis), template YAML de 35+ campos, referências de mercado.
- **`Autopecas-LLM.md`** -> exemplo few-shot e template canônico de profundidade máxima.

---

## 💻 Gotchas Windows / PowerShell

Pastas-raiz com diacríticos: `Concessionários`, `Distribuidores de Peças`, `Autopeças`, `Combustíveis`, `Associações`, `Cooperativas Agroindustriais`. Neste host Windows + PowerShell:
- `Get-ChildItem` / `Get-Content` posicional pode **FALHAR** em caminhos com acento. Use `-LiteralPath`:
  `Get-ChildItem -LiteralPath 'D:\gemini-cli-main\gemini-prj\rag-automation\Concessionários'`
- A ferramenta de busca Glob pode não casar abaixo de pastas com acento; em dúvida, use `-LiteralPath` ou caminho absoluto completo (lê de forma confiável).
- A pasta `new/` não tem acentos — sem gotchas para ela.

---

## 💎 Padrão-Diamante v3.0 (Destaques)

- **YAML Puro:** Sem emojis, sem comentários inline, `cnpj_raiz` sempre entre aspas.
- **Wikilinks:** Linkar **todos** os sócios, marcas de caminhão e marcas de produto.
- **Tags de Confiança:** `✅` (Confirmado), `🔵` (Inferido), `🟡` (Plausível), `⚠️` (Hipótese), `❌` (Refutado).
- **CNPJs Baixados:** Devem ser documentados na nota (histórico), mas **NUNCA** entram no `indice-notas.csv`.

---

## 📂 Taxonomia de Pastas

| Pasta | Descrição |
|---|---|
| `Associações/` | Associações de classe e proteção veicular. |
| `Autopeças/` | Varejistas independentes (lojas locais). |
| `Concessionários/` | Concessionárias OEM (subpastas por marca). |
| `Distribuidores de Peças/` | Nacionais, Regionais e Locais. |
| `Oficinas/` | Oficinas independentes (subpastas por UF). |
| `Transportadoras/` | Empresas de transporte (subpastas por UF). |
| `new/` | Staging area (as notas na raiz de `new/` são as canônicas). |
| `_legacy/` | Código morto e scripts depreciados (apenas referência). |

---

## 🆕 Atualizações 2026-06 — Motor, regras vivas e ferramentas

**Motor:** o agente é o **Claude** (`claude -p` headless via `orquestrar.py`) — o Gemini CLI perdeu auth (tier descontinuado). Gemini fica como engine `gemini-api` **dormente** (HTTP, key em env). `agy`/Antigravity **não roda headless no Windows** (bug não-TTY). A "Arquitetura Gemini Unificada" acima é histórica.

**Regras de conteúdo (vivas — embutidas no prompt da síntese + no gate):**
- **Cidade = info positiva → wikilink.** Presença física (matriz/filial, MESMO baixada) vira `[[Cidade-UF]]`. Na tabela "Unidades identificadas" a coluna Cidade-UF é SEMPRE wikilink (status "baixada" vai na Observação). Auto-fix em `normalize_note`.
- **Marca declarada pela própria empresa = comercializada CONFIRMADA → wikilink ✅.** A declaração no site/catálogo dela BASTA; não rebaixar para 🟡 nem exigir fonte externa só para linkar.
- **Grupo econômico:** enumerar empresas-irmãs/coligadas POR NOME (snowball pelos sócios; irmãs podem ter marca/CNPJ-raiz DIFERENTE). Regra: "**N declaradas ≠ M listadas = GATILHO de busca, não lacuna**". NÃO inventar vínculo sem evidência pública (ex.: Vespor/Sky — QSA público sem Tolardo → correto NÃO listar; vínculo não-público é trabalho humano).
- **Cautela em UMA seção:** `## ⚠️ Pontos de atenção` (sempre presente). `Divergências identificadas` só com conflito real de fonte (R16). O selo "Conferir antes de promover" foi **descontinuado/consolidado**.
- **Marcas (canon):** as formas de wikilink são governadas por **`registros/POLITICA_MARCAS.md`** (marca de produto vs holding; sigla ambígua→forma longa; topônimo→desambigua; marca distinta NÃO colapsa). Registro deve ficar sem circular/cadeia/casing.

**Gate editorial agora é SEMÂNTICO** (não numérico): refutada=corrige; inconclusiva=1 passe de rebaixamento→🟡, depois aceita. (O "piso 90" da Regra 3 acima está **aposentado**.)

**Ferramentas do `validar_nota_osint.py`:**
- `--finalize <nota>` — auto-fix + gate estrutural.
- `--conformidade` — audita `new/` (formato pelo **timestamp** do rodapé; cautela; marcas canônicas).
- `--canonizar [<nota>]` — aplica `marcas_aliases.json` a notas existentes. **Sem alvo = DRY-RUN**; `--apply` grava em lote.
- `--merge-cautelas [<nota>]` — funde seções ⚠️ duplicadas; remove Divergências vazias.
- `--registro-check` — integridade do registro de marcas (circular/cadeia/casing).
- `python testes.py` — **suíte de regressão (69 testes); rodar SEMPRE após mexer no código.**

**Otimizações em `orquestrar.py`:** valida CNPJ (dígitos) antes de gastar frentes; cache de claims 3/3 confirmados (zero-loss, com passe final completo); guard de identidade nome+cidade (sinaliza homônimo); custo por estágio no relatório.

**Estado/pendência:** notas novas saem com rodapé `_Nota gerada em DD/MM/AA HH:MM:SS_` (o timestamp = formato novo). Pendente: refazer as ~66 notas Gemini antigas (sem rodapé), **deduplicando por CNPJ-raiz antes** (uma nota por empresa).

**Repo:** `github.com/matheusmdrugovich/rag-automation-osint` (privado; só código/config/docs — notas e dados de empresa NÃO versionados, ver `.gitignore`).

---
*Este arquivo é a fonte autoritativa. Em caso de dúvida, siga o GEMINI.md.*
