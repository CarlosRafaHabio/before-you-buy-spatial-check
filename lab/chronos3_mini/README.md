# CHRONOS-3 MINI — Laboratório Cloud R5.1 (KEY10 / Research Lab)

Regime: ISOLATED_LAB · PUBLIC_SOURCES_ONLY · SYNTHETIC_DATA_ONLY · ZERO_SPEND · EVIDENCE_FIRST
Data da execução: 2026-12-07 (UTC). Ambiente: Claude Code Cloud, container efêmero.

> **Atualização R5.2 (2026-12-07):** os hosts do Hugging Face foram liberados. Os pesos foram baixados e verificados
> (commit `5cb6b99d…`, apache-2.0, 5/5 hashes) e a bateria sintética foi executada no modelo real.
> **Ver [`RESULTS_R5.2.md`](RESULTS_R5.2.md).** As seções abaixo registram o estado R5.1 (bloqueio) e os achados de
> código, confirmados no R5.2.

## 1. Status R5.1 (histórico): STOP PARCIAL. Nenhuma inferência do Chronos-3 Mini foi realizada.

**Impedimento essencial de acesso.** A política de rede do ambiente recusa todos os hosts do Hugging Face
(`huggingface.co`, `hf.co`, `cdn-lfs.huggingface.co`, `cas-bridge.xethub.hf.co`, `cas-server.xethub.hf.co`): o proxy de
egress responde **HTTP 403, "no rule or network setting allows this host"**
(evidência: `logs/fetch_weights_attempt.log`, `logs/env_check.log`). Os pesos públicos de `amazon/chronos-3-mini` só
existem nesse host. O regime proíbe alterar permissões e configuração, então a liberação não foi solicitada.

Consequência: **os itens 3 a 8 da missão ficaram bloqueados para o modelo real.** Nada neste diretório é resultado
preditivo nem computacional do Chronos-3 Mini. O que foi executado:

| Missão | Status | Evidência |
|---|---|---|
| 1. Conectividade, isolamento, HW | **FEITO** | `logs/env_check.log` |
| 2. Dependências isoladas | **FEITO** (venv descartável, hash verificado, reprodução do zero validada) | `setup_env.sh`, `requirements.lock.txt` |
| 3. Pesos, versão, licença, hashes | **BLOQUEADO** (pesos/licença do checkpoint) · **FEITO** (pacote) | §3 |
| 4–8. Inferências, quantis, agregação, coerência, desempenho | **BLOQUEADO para o modelo real** · harness pronto e validado em dry-run | `run_chronos3_tests.py`, §5 |
| 9. Scripts reproduzíveis | **FEITO** | §6 |

## 2. Ambiente (fato, medido)

- CPU: 4 vCPU Intel Xeon @ 2.30 GHz (KVM), com AVX2, AVX-512, AVX512-BF16 e AMX. **Sem GPU.**
- RAM: 15 GiB; disco livre ≈ 55 GiB; Python 3.13.18.
- Rede: saída só pelo proxy da sessão. PyPI e `raw.githubusercontent.com` liberados; `download.pytorch.org` e Hugging
  Face bloqueados; API do GitHub para `amazon-science/*` não habilitada nesta sessão.
- Isolamento: venv em diretório temporário da sessão; nenhuma configuração global alterada; container efêmero.

## 3. Proveniência e hashes

| Item | Resultado | Grau |
|---|---|---|
| Wheel `chronos_forecasting-3.0.0-py3-none-any.whl` (179 610 bytes) | SHA-256 `8d0fada954b4823477ecfe5d06672183083bb6081751541cdc0184afe3894119` = esperado = PyPI JSON | fato |
| sdist 3.0.0 (PyPI, não usado) | SHA-256 `0a2c3b164c4bbd8484d4669e6fa2ae138292a00178091deff47f0974021e0a8e` | fato (metadado do PyPI) |
| Wheel × commit `e92ce1f306e69c4a2f734057178dc33b7d11e218` | **32/32** arquivos `.py` idênticos byte a byte a `src/chronos/` no commit; `__version__ = "3.0.0"` nos dois | fato |
| Licença do pacote | Apache-2.0 (METADATA do wheel + LICENSE) | fato |
| Licença, commit e hashes do **checkpoint** `amazon/chronos-3-mini` | **NÃO VERIFICADOS** (host bloqueado) | — |
| Arquitetura do Mini (nº de parâmetros, níveis de quantil, contexto máx., `use_aggregation_head`) | **DESCONHECIDA** (o `config.json` está no host bloqueado) | — |

Dependências resolvidas (PyPI): torch 2.15.0 (build CUDA 13.2 do PyPI, roda em CPU; ≈5,5 GB de venv),
transformers 5.26.0, accelerate 1.16.0, numpy 2.5.5, pandas 3.1.2, einops 0.8.2, huggingface-hub 2.6.0,
safetensors 0.8.0. Lista completa: `requirements.lock.txt`.

## 4. Achados da leitura do código-fonte verificado (fato; valem para qualquer peso)

Lidos em `chronos/chronos3/{pipeline,model,aggregation,config}.py` na versão 3.0.0 verificada acima.

1. **A não negatividade é pós-processamento, não propriedade do modelo.** `clip_nonnegative=True` (default) faz
   `clamp(min=0)` quando o contexto é ≥ 0. A massa de probabilidade que o modelo põe abaixo de zero é empilhada em 0 mm.
   Isso pode inflar artificialmente P(chuva = 0). Precisa ser medido com pesos reais (o teste `nonneg_raw` faz isso).
2. **Quantis monótonos por construção.** A mediana mais/menos somas cumulativas de `softplus`, e depois `cummax` na
   inferência. Monotonicidade nos níveis é garantida e não é evidência de qualidade.
3. **A agregação (soma, máximo e mínimo) vem de um head separado e opcional.** `Chronos3Config.use_aggregation_head`
   tem default `False`. Se o checkpoint Mini não tiver o head, `aggregation=` levanta erro. Isso é **desconhecido** até o
   `config.json` ser lido (teste `T0.agghead`).
4. **Garantias do head de agregação** (código): `min ≤ média ≤ máx` no espaço normalizado. O quantil do máximo fica ≥
   o máximo dos quantis por passo, e o do mínimo ≤ o mínimo, via correção `softplus`. É um limite matematicamente válido
   (q-quantil de max ≥ max dos q-quantis marginais). Porém:
   - essa garantia vale contra os quantis **brutos internos** do mesmo forward. O `predict()` padrão sem agregação usa
     `context_upsampling` (contexto ≤ 1024 passos → upsampling ×4), e a agregação **desliga** upsampling, symmetric
     averaging e trend differencing. As duas APIs não são coerentes entre si por construção;
   - **o aninhamento entre janelas não é garantido** (soma de 1 dia ≤ 3 dias ≤ 7 dias, idem para o máximo). Cada janela
     é uma saída separada do head. Isso exige teste empírico com pesos reais (`*.nesting`).
5. **`snap_integers=True` (default) quebra a coerência dos agregados.** O arredondamento é aplicado a cada agregado de
   forma independente. Reproduzido no dry-run: contexto seco com um único dia de 2,0 mm → **soma(q50) = 1 mm com
   máx(q50) = 0 mm**, o que é impossível. Com `snap_integers=False` houve 0 violações. Para dados de 0,1 mm de resolução,
   janelas cujos valores são todos inteiros (secas, ou com chuvas "redondas") ativam o arredondamento.
   **Recomendação: `snap_integers=False` para precipitação.**
6. **`cross_learning=True` (default): a previsão de uma série depende das outras do lote** (e do `batch_size`). Numa
   avaliação ou operação por estação, os resultados mudariam conforme o agrupamento. Use `cross_learning=False`
   (o teste `T4` mede o efeito; com False, a independência foi verificada no dry-run, erro ≤ 1,5e-5).
7. Contexto: `context_length=28` trunca corretamente (verificado em dry-run: entrada de 90 dias com `context_length=28`
   é idêntica à entrada de 28 dias). O horizonte 7 cabe num único forward se `model_prediction_length ≥ 7`; isso
   não está verificado para o Mini (o tamanho do patch de saída vem do `config.json` do checkpoint; o teste `T0.h7` verifica).
8. Probabilidades de excedência derivadas de quantis só cobrem o intervalo dos níveis do modelo (ex.: 0,01–0,99). Eventos
   além do quantil extremo **não são representáveis**. Isso é uma limitação relevante para extremos de precipitação.

## 5. Dry-run do harness (NÃO é Chronos-3 Mini)

`selftest_random_init.py` monta um `Chronos3Model` **de brinquedo com pesos aleatórios** (≈0,95 M parâmetros) usando o
código 3.0.0 verificado, e roda a bateria completa. Serve só para dois fins: provar que os scripts funcionam e separar
as propriedades impostas pelo código das que dependem dos pesos. Resultado: 668 PASS / 13 FAIL / 172 INFO
(`logs/dryrun_random_init_NOT_CHRONOS3/`).

- **Impostas pelo código (PASS com pesos arbitrários; espera-se o mesmo no Mini):** formas, finitude, monotonicidade
  dos quantis, não negatividade após clip, `min_q ≤ max_q`, limites de Fréchet do head, agregado de 1 dia = previsão
  bruta do dia 1, determinismo em CPU, truncamento do contexto, fallback zero para contexto todo NaN, independência de
  lote com `cross_learning=False`.
- **FAIL que é do código:** `seasonal_window.def.h7.sum_bounds`, causado por `snap_integers` (achado 5).
- **FAIL sem significado aqui:** os 12 `sum.nesting` dependem dos pesos. Pesos aleatórios não dizem nada sobre o Mini.
  O único ponto informativo é que o código **não impede** a violação.
- Latências e throughput do dry-run (≈3 ms por série; ≈5 000–9 000 séries/s) são de uma rede de brinquedo e **não
  estimam** o Mini.

## 6. Scripts (reproduzíveis)

| Arquivo | Função |
|---|---|
| `env_check.sh` | Hardware, Python e alcance dos hosts necessários (somente leitura) |
| `setup_env.sh` | venv descartável; baixa o wheel 3.0.0 e **aborta se o SHA-256 divergir**; instala as versões do lock |
| `requirements.lock.txt` | Versões exatas da execução |
| `fetch_weights.py` | Resolve a revisão para um commit, baixa o checkpoint e confere **cada arquivo** contra os metadados do Hub (SHA-256 LFS / git blob SHA-1). Falha fechado se a licença não estiver na allowlist (`apache-2.0`) e grava o manifesto. Com `--verify-only`, reconfere uma cópia transferida |
| `synthetic_precip.py` | Gerador de Markov + gama com ciclo anual. Oito cenários: úmido, seco, sazonal, extremo recente, tudo zero, pico isolado, lacunas NaN e mm inteiros |
| `run_chronos3_tests.py` | Bateria T0–T6: metadados; por passo h = 1, 3, 7 (default e bruto); agregação soma/máx/mín com limites, aninhamento, Fréchet e coerência com a API padrão; determinismo; dependência de lote; bordas; latência, throughput e RSS |
| `selftest_random_init.py` | Dry-run do harness (rotulado em todas as saídas) |
| `evaluate_local.py` | Avaliação rolling-origin **na máquina que tem os dados** (nada é enviado). Compara Chronos com climatologia (mesma janela sazonal, só anos anteriores) e com o empírico do contexto. Métricas: CRPS (via pinball), cobertura 10–90 e 1–99, Brier para >1/10/25/50 mm e CRPSS com IC por block bootstrap, em comparação **pareada** |

Execução quando os pesos estiverem acessíveis:

```bash
VENV_DIR=./.venv-chronos3 bash setup_env.sh
./.venv-chronos3/bin/python -I fetch_weights.py --out ./weights/chronos-3-mini          # pin + hashes + licença
./.venv-chronos3/bin/python -I run_chronos3_tests.py --model ./weights/chronos-3-mini --out ./results_mini
./.venv-chronos3/bin/python -I evaluate_local.py --model ./weights/chronos-3-mini --csv LOCAL.csv --out ./eval_local
```

Caminho alternativo, sem alterar este ambiente: rodar `fetch_weights.py` numa máquina com acesso ao Hugging Face,
transferir a pasta com o manifesto e validar no destino com `fetch_weights.py --verify-only DIR`.

## 7. Capacidade demonstrada × não avaliada

- **Demonstrado:** o pacote oficial 3.0.0 instala de forma reprodutível e verificável neste tipo de máquina (CPU), com
  proveniência fechada até o commit. O harness de teste e de avaliação está pronto e validado.
- **Não demonstrado:** que o Chronos-3 Mini carrega e roda aqui, a memória e a latência dele, se ele tem head de
  agregação, o comportamento bruto em séries com muitos zeros e com extremos, e a coerência empírica dos agregados.
- **Não avaliado (e não avaliável com dados sintéticos):** capacidade preditiva meteorológica. Bons resultados em
  dados sintéticos também não a demonstrariam: o gerador é um modelo de Markov + gama, e um bom ajuste a ele não implica
  habilidade em chuva real (convecção, frentes, orografia).

## 8. Riscos e o que mudaria as conclusões

- Se o Mini **não tiver** `use_aggregation_head`, a agregação direta (item 6 da missão) deixa de ser possível nele. Só
  sobraria agregar os quantis por passo, o que é **incorreto** para soma e máximo, porque quantis não são aditivos.
- Se a licença do checkpoint não for Apache-2.0, `fetch_weights.py` para e o uso exige revisão.
- A recomendação de `snap_integers=False` se baseia num mecanismo de código confirmado. A frequência real do problema
  com o Mini é desconhecida.
- Estimativa (confiança média): o Mini deve caber com folga em 15 GiB de RAM em CPU. Não há medida que sustente isso.

## 9. HOLDs e limites respeitados

Nenhum dado meteorológico real nem documento do FARMENS foi usado ou transferido. Nenhuma API paga ou crédito.
Nenhum treinamento (o pacote nem suporta fine-tuning do Chronos-3). Nenhuma mudança de configuração global, permissão ou
política de rede. Nenhuma mudança canônica. Nenhum modelo substituto foi apresentado como Chronos-3.
