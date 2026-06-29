# Política de canonicalização de marcas (wikilinks)

> Define **qual forma** uma marca recebe no wikilink `[[...]]`. O registro operacional é
> `registros/marcas_aliases.json` (apelido → canônico); este arquivo explica **o porquê**, pra
> decisões futuras (humanas ou do LLM) seguirem a mesma lógica.

## Princípio
A forma canônica é a que o **mercado de autopeças usa para o produto** e que é **inequívoca**.
Não é "sempre curto" nem "sempre o nome jurídico" — é **desambiguação**.

## Regras de decisão
1. **Marca de produto ≠ empresa-mãe.** Use a marca do produto no contexto de autopeças; o nome
   corporativo só quando se fala da holding/empresa.
   - Ex.: lâmpada **Philips** vendida por autopeças = `[[Philips]]`. A multinacional holandesa = `[[Koninklijke Philips N.V.]]`. São **entidades distintas** no vault.
2. **Marca específica e reconhecível → forma curta.** Nome próprio que não colide com outras coisas.
   - Ex.: `[[Autopoli]]`, `[[Aspöck]]`, `[[DAF]]`, `[[Noma]]`.
3. **Sigla/nome ambíguo → forma longa que desambigua.** Se a forma curta significa muitas coisas, qualifique.
   - Ex.: `IVA` (imposto, nome próprio, etc.) → `[[IVA Autopeças]]`.
4. **Colisão com topônimo → desambiguar.** Nome que é também cidade/lugar.
   - Ex.: `Marília` (cidade de SP) → `[[Indústria Marília]]`.
5. **Sigla pouco comum e já distintiva → pode ficar curta.**
   - Ex.: `[[AMS]]`.
6. **Apelido de mercado → nome oficial conhecido.** Quando o apelido é gíria do balcão.
   - Ex.: `Pistões KS` / `KS` → `[[KS Kolbenschmidt]]`; `Rei Coxins` → `[[Suporte Rei]]`.

## Decisões registradas (até 2026-06-25)
| Aparece como | Wikilink canônico | Regra |
|---|---|---|
| Philips (produto/lâmpada) | `[[Philips]]` | 1 (marca de produto) |
| Koninklijke Philips N.V. (holding) | `[[Koninklijke Philips N.V.]]` | 1 (empresa-mãe) |
| Autopoli / Autopoli Automotive Technology / …Ltda. | `[[Autopoli]]` | 2 |
| Aspöck / Aspöck Systems | `[[Aspöck]]` | 2 |
| DAF / DAF Trucks | `[[DAF]]` | 2 |
| Noma / Noma do Brasil | `[[Noma]]` | 2 |
| IVA / IVA Autopeças | `[[IVA Autopeças]]` | 3 (ambíguo) |
| Marília / Indústria Marília / …de Auto Peças | `[[Indústria Marília]]` | 4 (topônimo) |
| AMS / AMS Componentes | `[[AMS]]` | 5 |
| KS / Pistões KS | `[[KS Kolbenschmidt]]` | 6 |
| Rei Coxins / Rei dos Coxins | `[[Suporte Rei]]` | 6 |
| Durex (fita, genérico) / Durex Adesivos (empresa) | `[[Durex Adesivos]]` | 1 (a EMPRESA, não o genérico de fita) |
| Parker / Parker Hannifin | `[[Parker]]` | 2 |
| Taranto / Taranto Pistões | `[[Taranto]]` | 2 |
| EuroRicambi / Euroricambi | `[[Euroricambi]]` | grafia oficial (r minúsculo) |
| Jost / Jost Brasil | `[[Jost]]` | 2 |
| Norgren / IMI Norgren | `[[IMI-Norgren]]` | forma escolhida para o vault |
| Monroe Axios (linha) **≠** Monroe | `[[Monroe Axios]]` e `[[Monroe]]` | marcas DISTINTAS — NÃO colapsar uma na outra |
| DS / DS Indústria | `[[DS Tecnologia Automotiva]]` | 3 (sigla ambígua → razão social) |

## Integridade do registro (rodar `--registro-check`)
O canon auto-aprende e pode gerar **conflito circular** (A→B e B→A), **cadeia** (A→B→C colapsa marcas) ou **casing** (COFAP/Cofap). O registro deve ficar **limpo dos três**. Sempre que aprender/editar marcas, rodar:
`python validar_nota_osint.py --registro-check` (exit 0 = ok). Marca distinta (ex.: Monroe Axios) **nunca** deve virar outra (Monroe).

## Como aplicar
- **Notas futuras:** automático — o orquestrador lê `marcas_aliases.json` na canonicalização.
- **Notas existentes (alvo!):** `python validar_nota_osint.py --canonizar "new/<Nota>.md"` (sempre com **alvo**, nunca em lote sem necessidade).
- **Nova decisão:** adicione a entrada no `marcas_aliases.json` E registre o porquê na tabela acima.
