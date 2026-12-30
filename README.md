# Varredura de leilões infrutíferos (SP)

Lê sites de leiloeiros, separa os lotes de São Paulo que passaram por uma ou mais praças sem receber lance e gera um relatório com filtros. Abre mostrando carros de 2000 em diante; imóveis, motos, caminhões e outros itens também são coletados.

## Usar

Precisa só do Python 3.9 ou mais novo, sem instalar pacotes.

- Windows: dois cliques em `VARRER.bat`
- Terminal: `python varredura.py` (`--sem-abrir` não abre o navegador)

Os resultados ficam em `saida/`: `relatorio.html` (filtros) e `leiloes.csv` (Excel). Essa pasta não vai para o Git.

## Situações

| Situação | Significado |
| --- | --- |
| Infrutífero | Todas as praças terminaram sem lance |
| Infrutífero, em venda direta | As praças falharam e o lote está em venda direta ou recebendo propostas |
| Praça anterior infrutífera | Uma praça falhou e ainda há outra marcada |
| Provável infrutífero | O lote saiu do site depois da última data e não tinha lance na última leitura |

A classificação vem das datas e do contador de lances de cada site, não de certidão do processo. Confirme no edital ou com o leiloeiro antes de dar lance.

## Fontes

Mega Leilões, Grupo Lance, D1Lance e Leilões Judiciais (este pelo sitemap e pela API pública, porque o robots.txt veta a paginação).

Ficaram de fora os sites que bloqueiam robôs, como Sodré Santoro, Superbid, Milan e Lance Já.

Se um site mudar de layout, o relatório avisa que a fonte falhou e mantém os lotes da última leitura. Cada fonte é uma função em `varredura.py`, registrada em `FONTES`.

## Página pública

https://joaoluzdesign.github.io/varredura-leiloes/ mostra a última varredura. O GitHub Actions roda `.github/workflows/diaria.yml` todo dia por volta das 6h17 (horário de Brasília), guarda o histórico em `dados/` e republica a página. Para rodar fora do horário: aba **Actions → Varredura diária → Run workflow**.
