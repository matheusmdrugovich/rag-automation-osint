# Automação de Fluxo OSINT - Aftermarket Pesado

Este diretório contém a arquitetura para a automação do fluxo OSINT do vault Drugovich, focada no saneamento e evolução da inteligência comercial.

## 🏗️ Arquitetura Unificada

1.  **Agente Único (Gemini CLI):** Atua como o cérebro do pipeline. Realiza pesquisa OSINT, redige notas no **Padrão-Diamante v3.0** e revisa o conteúdo até atingir a nota técnica 9.0+.
2.  **Validador Técnico (`validar_nota_osint.py`):** Script Python que garante a integridade estrutural (YAML, seções, wikilinks) e realiza a indexação segura no `indice-notas.csv`.
3.  **Interface de Entrada (`fila_cnpjs.xlsx`):** Arquivo Excel que serve como a fila mestre de trabalho para novos CNPJs. Substitui os controles CSV antigos para interação humana.

## 🚀 Como Usar

### 1. Preparar a Fila
Insira os CNPJs (como texto) na coluna `cnpj` do arquivo `fila_cnpjs.xlsx`.

### 2. Validar e Indexar
O fluxo operacional agora é centrado no Gemini CLI, utilizando o validador para gates técnicos:
```bash
# Sincronizar a fila com o índice (detectar o que já existe)
python validar_nota_osint.py --fila fila_cnpjs.xlsx

# Gate determinístico: auto-corrige o mecânico + valida bloqueadores duros
# Exit 0 = APROVADO (pronto p/ indexar) | Exit 2 = BLOQUEADO (corrigir e repetir)
python validar_nota_osint.py --finalize "new/Nome.md"
python validar_nota_osint.py --finalize "new/Nome.md" --json   # p/ orquestrador

# (diagnóstico) Validar sem auto-corrigir
python validar_nota_osint.py --empresa "Nome da Empresa"

# Indexar uma nota aprovada (após Gate Duplo)
python validar_nota_osint.py --indexar "new/Nome.md"
```

## 📖 Regras e Procedimentos
Consulte o arquivo **[[GUIA_PROJETO.md]]** para a documentação soberana sobre:
-   Padrão-Diamante v3.0.
-   Ciclo operacional por CNPJ (6 rodadas).
-   Critérios de Gate Duplo (Técnico + Editorial).

## 🛠️ Requisitos e Legado
-   **Dependências:** `pip install openpyxl pyyaml` (necessário para manipulação da fila Excel e YAML).
-   **_legacy/:** Scripts antigos (`orquestrador_osint.py`, `worker_gemini.py`, etc.) foram movidos para esta pasta e são considerados **código morto**, mantidos apenas para referência histórica.

---
*Este repositório é estritamente pt-BR.*
