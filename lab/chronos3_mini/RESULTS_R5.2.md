# CHRONOS-3 MINI — R5.2: primeira execução real (dados SINTÉTICOS)

Data: 2026-12-07 (UTC). Base: commit `8d8665a` do branch `claude/chronos-3-mini-test-0w5rob`.
Os hosts do Hugging Face foram liberados no ambiente. Nenhum dado real do FARMENS foi usado. Os pesos ficaram fora do
repositório git e não foram enviados ao GitHub.

> **Escopo.** Tudo abaixo mede comportamento computacional e matemático em séries sintéticas. **Nada aqui demonstra
> capacidade preditiva meteorológica.** As comparações com o gerador sintético mostram como o modelo se comporta diante
> de um processo conhecido, e não a qualidade dele em chuva real.

## 1. Pesos: revisão, licença e hashes (fato)

`fetch_weights.py --out … --revision 5cb6b99d5bc3d8c2817dd54045e683835aba4746 --allowed-licenses apache-2.0`
terminou com exit 0 em 6,4 s (`logs/mini_run_5cb6b99/MANIFEST.chronos3-mini.json`).

- Revisão oficial: `main` = commit `5cb6b99d5bc3d8c2817dd54045e683835aba4746` (última modificação em
  2026-12-04 23:14 UTC; não há tags). Repositório público e não restrito (`gated=False`).
- Licença: `apache-2.0`, conforme o card e a tag `license:apache-2.0`.
- 5/5 arquivos foram verificados contra os metadados do Hub:

| Arquivo | Bytes | SHA-256 (local) | Verificação |
|---|---|---|---|
| `model.safetensors` | 92 882 932 | `dc42c2b3f18cfac3838af76fc325a54a88ddf44b170268a80f719b133504ca4c` | = SHA-256 LFS do Hub |
| `config.json` | 2 220 | `3cef5aa4c2a8621292c12b2918b43a817a303efca30af38859726c4245a7b014` | git blob SHA-1 `0a148325…` = Hub |
| `README.md` | 8 271 | `7ed5d3e793bcde09ce8f3df9dbede474cf18ca53a3e13fb5bb16c616213952eb` | git blob = Hub |
| `TRAINING_DATA.md` | 15 454 | `06ce0ffa4f1a46a8833b284e973e201e9dc1537f796ab1bf4699c01ee6b5ce54` | git blob = Hub |
| `.gitattributes` | 1 519 | `11ad7efa24975ee4b0c3c3a38ed18737f0658a5f75a0a96787b576a78a023361` | git blob = Hub |

- O transporte Xet funcionou, então `HF_HUB_DISABLE_XET=1` **não foi necessário**.
- Checkpoint (`config.json`):
  - 46 430 990 parâmetros, d_model 512, 6 camadas, armazenado em fp16 e carregado em fp32 na CPU;
  - contexto máximo de 32 768 passos e patch de 16;
  - até 64 patches de saída (1024 passos num único forward);
  - **103 níveis de quantil (0,001 a 0,999)**;
  - **`use_aggregation_head: true`**;
  - `text_config` presente (Qwen3-Embedding-0.6B). Só é baixado se texto for usado, e não foi.

## 2. Bateria sintética (`run_chronos3_tests.py`, 16 séries × 8 cenários, contexto 28, h = 1/3/7)

Resultado: **636 PASS · 45 FAIL · 172 INFO**, em 3 min 26 s (`logs/mini_run_5cb6b99/battery.log`,
`results.json`). Investigação das magnitudes: `investigation.json` e `wetprob_tail.json`.

### Aprovados (fato)
- Carga em 1,4 s; contexto de 28 dias e h = 7 num único forward, sem desenrolamento autorregressivo.
- Formas e finitude corretas; quantis monótonos em todos os cenários, tanto no modo padrão quanto no bruto.
- Não negatividade no modo padrão: o clip garante, como esperado.
- Agregação direta de soma, máximo e mínimo funciona:
  - `min_q ≤ max_q` sempre;
  - o agregado de 1 dia é idêntico à previsão bruta do dia 1;
  - os limites de Fréchet valem (máx ≥ máx dos quantis por passo; mín ≤ mín);
  - o resultado não depende de `prediction_length` (h vs 7).
- Determinismo exato em CPU; truncamento do contexto correto; contexto totalmente ausente → 0; contexto de 10 dias
  funciona.
- Com `cross_learning=False`, a previsão é independente do lote (diferença ≤ 1,8e-4 mm).

### Reprovados e anomalias, com magnitude
1. **`h·min ≤ soma ≤ h·máx` violado: 100% das violações vêm de `snap_integers`.** Houve 240 violações no modo padrão
   (cenários seco, sazonal, tudo zero, pico isolado e mm inteiros) e **0 com `snap_integers=False`** (fato, D em
   `investigation.json`). Isso confirma no modelo real o mecanismo que tinha sido previsto pelo código.
2. **Aninhamento entre janelas (1 ≤ 3 ≤ 7 dias): falhas pequenas no modo padrão.**
   - Soma e máximo: violações ≤ 0,77 mm no total e 0 a 0,17 mm nos níveis centrais (5 a 95%).
   - **Mínimo**: violações em 1 a 5% dos níveis centrais, de até **1,6 mm** (cenário de pico isolado).
   - No modo bruto, sem clip, as violações da soma chegam a 111 mm. São consequência da massa negativa (somas de
     valores negativos ficam mais negativas com a janela) e não de incoerência do head.
   - Inferência: para uso operacional, o mínimo agregado precisa de pós-processamento monótono (ex.: `min_7 ≤ min_3`
     forçado). A soma e o máximo estão praticamente coerentes.
3. **A previsão do dia 1 muda conforme o horizonte pedido** (h = 1 vs h = 7).
   - No modo bruto a diferença é **0**. No padrão, que usa `context_upsampling`, ela chega a **40 mm na mediana**
     (até 90 mm nos níveis centrais) no cenário de extremo recente, e a ~0,5 mm na mediana nos demais.
   - Causa (fato): o upsampling ×4 gera 4 passos para h = 1 (1 patch) e 28 passos para h = 7 (2 patches), ou seja,
     forwards diferentes.
   - Recomendação: fixar um único `prediction_length` (7) e extrair h = 1 e 3 dele; nunca misturar chamadas.
4. **Cauda absurda com contexto todo seco.**
   - Após 28 dias secos, no modo padrão, o quantil 0,999 vai a 11, 49, 117, 216, 177, **2297 e 2861 mm** nos dias 1 a 7.
     O 0,995 chega a 306 mm e o 0,99 a 52 mm.
   - Sem upsampling os valores são **10× menores** (0,999 até 289 mm; 0,99 ≤ 1 mm).
   - Causa (inferência forte): o upsampling combinado com escala nula (contexto zero).
   - O agregado da soma em 7 dias tem 0,999 = 2301 mm.
   - Implicação: os níveis ≥ 0,99 não são confiáveis em contextos secos. Isso afeta o Brier para extremos e a
     estimativa de excedência.
5. **Dependência de lote com `cross_learning=True` (default):** a mesma série muda até 0,87 mm na mediana, 6,4 mm nos
   níveis centrais e 96 mm na cauda, conforme as outras séries do lote. Avaliação e operação precisam de
   `cross_learning=False`.
6. **Massa negativa bruta:** antes do clip, de 15% a 50% dos valores de quantil ficam abaixo de 0 (3% no cenário tudo zero) (mínimo bruto de
   −56 mm no cenário de extremo recente). O clip transforma essa massa em "chuva = 0".

### Viés de chuva fraca contra o gerador conhecido
Inferência, só sobre dados sintéticos.

| Cenário | P(≥ 0,1 mm) do modelo | P verdadeira | Último dia chuvoso: modelo / verdade | Último dia seco: modelo / verdade |
|---|---|---|---|---|
| úmido | 0,773 | 0,598 | 0,837 / 0,690 | 0,666 / 0,444 |
| seco | 0,166 | 0,072 | 0,759 / 0,242 | 0,116 / 0,058 |

O modelo **superestima a probabilidade de dia chuvoso**, sobretudo logo após um dia chuvoso, quando a persistência fica
exagerada. Limitação: o gerador de Markov de ordem 1 não é chuva real, e não se sabe se o viés existe em dados
observados.

## 3. Desempenho (fato, 4 vCPU, sem GPU, fp32, `torch` com 4 threads)

| Medida | Valor |
|---|---|
| Carga do checkpoint | 1,43 s · RSS após a carga ≈ 906 MB |
| Latência de 1 série, h = 1/3/7 (padrão) | mediana 19,0 / 19,8 / 22,2 ms (p90 ≤ 23 ms) |
| Latência de 1 série, agregado da soma em 7 dias | 25,1 ms |
| Throughput, h = 7, `cross_learning=False`, batch 128 | 388 séries/s (n = 128) · 384 séries/s (n = 2048, 5,3 s) |
| batch 512 | **pior**: 178 a 303 séries/s. Não aumentar o `batch_size` na CPU |
| Pico de RSS | 1,19 GB |

Estimativa: 2048 estações × 7 dias × (1 chamada por passo + 6 agregadas) levam ≈ 40 s nesta máquina.

## 4. Avaliação rolling-origin sobre CSV SINTÉTICO

Feita com `make_synthetic_csv.py` → `evaluate_local.py`, em 2 séries × 4 anos, passo de 7 dias e 310 casos pareados.
O CSV tem SHA-256 `aa0eadf0cf65c4d686bddb5bbad3980d6692c27acc0aeb46820fef2245493709`.

| Agregado | CRPSS vs climatologia | IC 95% (block bootstrap) |
|---|---|---|
| 1 dia | −0,054 | [−0,138; 0,010] |
| soma 3 d / 7 d | −0,117 / −0,171 | [−0,194; −0,058] / [−0,254; −0,113] |
| máx 3 d / 7 d | −0,071 / −0,092 | [−0,136; −0,023] / [−0,164; −0,030] |

Neste processo sintético, **a climatologia vence o Chronos-3 Mini** em todas as janelas de 3 e 7 dias, com IC abaixo
de zero. No 1º dia há empate estatístico. Esse resultado **não** permite concluir nada sobre chuva real. O gerador é
estacionário e de memória curta, e a climatologia de 3 anos do mesmo processo é quase ótima nesse cenário; em chuva
real (regimes, ENSO, sistemas sinóticos) o contexto pode valer mais. Mesmo assim, ele mostra que o Mini com 28 dias de
contexto **não substitui automaticamente uma baseline climatológica**. Isso precisa ser testado nos dados locais.

## 5. Recomendações para a avaliação local (passo seguinte)

1. Fixar `cross_learning=False`, `snap_integers=False` e um único `prediction_length=7` (o `evaluate_local.py` já faz
   os dois primeiros e usa h = 7).
2. Comparar `context_upsampling` True vs False nos dados reais, porque ele é a causa dos itens 3 e 4.
3. Pós-processar o mínimo agregado para garantir monotonia entre janelas; o mesmo vale para os níveis ≥ 0,99, ou
   simplesmente não usá-los, em contextos secos.
4. Exigir sempre baselines (climatologia sazonal) e CRPSS com IC. Um Brier para > 50 mm só deve ser reportado com
   número de eventos suficiente.
5. Contexto de 28 dias é uma escolha da missão, não do modelo (o limite é 32 768). Testar 90 e 365 dias também, porque
   o resultado sintético sugere que o contexto curto é a limitação.

**O que inverteria estas conclusões:** se em dados reais o upsampling melhorar o CRPS e a calibração, a recomendação 2
muda. Se o viés de chuva fraca não aparecer em observações, ele é artefato do gerador.
