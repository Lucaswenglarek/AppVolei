# Arquitetura

## 1. Decisão principal: Opção A (processamento em dispositivo dedicado)

```
 ┌──────────────┐  RTSP / HTTP / USB   ┌─────────────────────────────────────────┐   Wi-Fi / LAN   ┌──────────────┐
 │ Câmera fixa  │ ───────────────────▶ │ Computador dedicado (mini PC / Jetson)  │ ──────────────▶ │ Navegador:   │
 │ lateral da   │                      │  servidor Python local                  │  HTTP + WS      │ notebook,    │
 │ quadra       │                      │  captura → visão → regras → placar      │                 │ tablet, TV,  │
 └──────────────┘                      └─────────────────────────────────────────┘                 │ celular      │
                                                                                                    └──────────────┘
```

**Por que A, e não B, como base:**

| Critério | A: dispositivo dedicado | B: processamento na câmera |
|---|---|---|
| Compatibilidade com câmeras | Qualquer câmera que transmita vídeo | Depende de câmeras com IA programável (caras e proprietárias) |
| Desenvolvimento no Cloud | Python/OpenCV padrão, testável no Codespaces | SDKs proprietários, difícil de testar remotamente |
| Custo | Mini PC usado ou Jetson | Câmeras específicas por quadra |
| Evolução de modelos | Trocar o arquivo do modelo (ONNX) | Recompilar e gravar firmware |
| Latência | Baixa (rede local) | Muito baixa |

A Opção B continua possível: os módulos têm contratos explícitos
(`vision/interfaces.py`). Um dispositivo de borda pode rodar só a detecção e
enviar `BallDetection`s ao servidor, que segue com rastreamento, contato e regras.

**Por que interface web, e não app nativo:** roda em qualquer navegador
(Windows, Android, iPhone, TV), não exige Mac, Xcode nem lojas de apps e é
servida pelo próprio computador da quadra. Se um app iOS for necessário no
futuro, pode ser uma casca (WebView/PWA) compilada em serviço de nuvem
(ex.: Codemagic, Expo EAS, GitHub Actions macOS).

## 2. Tecnologias escolhidas

| Função | Tecnologia | Motivo |
|---|---|---|
| Linguagem do servidor | Python 3.10+ | Ecossistema de visão computacional, roda em Windows, Linux e Jetson |
| Captura e processamento | OpenCV (`opencv-python-headless`) | Lê USB, RTSP, HTTP e arquivos com uma única API. Código aberto |
| Geometria | NumPy (homografia DLT própria) | Testável sem câmera, sem dependências extras |
| API e tempo real | FastAPI + WebSocket + MJPEG | Leve, assíncrono, documentação automática em `/docs` |
| Interface | HTML/CSS/JS puro (módulos ES) | Sem etapa de build, fácil manutenção |
| Persistência | Arquivos JSON locais (escrita atômica) | Zero configuração. Pode migrar para SQLite |
| Testes e CI | pytest, ruff, GitHub Actions | Gratuitos, rodam no Cloud |
| Ambiente Cloud | GitHub Codespaces (`.devcontainer`) | Editar, rodar e testar pelo navegador |
| **Fase 2+: detecção** | YOLO (ex.: YOLOv8n/YOLO11n) treinado com imagens de vôlei de praia, exportado para **ONNX Runtime** | Executa em CPU, GPU NVIDIA (CUDA/TensorRT) ou Apple (Core ML) sem mudar o código. Treino gratuito no Google Colab ou Kaggle |
| **Fase 2+: rastreamento** | Filtro de Kalman + associação por distância | Prevê a posição durante oclusões. Barato em CPU |

> Atenção às licenças: o pacote `ultralytics` (YOLOv8/11) é AGPL-3.0. Para uso
> comercial fechado, avalie a licença comercial ou alternativas permissivas
> (ex.: RT-DETR, YOLOX ou NanoDet com licença Apache-2.0). O código deste projeto
> não depende do `ultralytics` em tempo de execução: o modelo exportado em ONNX
> roda no ONNX Runtime (MIT).

## 3. Módulos e estrutura de pastas

```
beach-referee-ai/
├── src/beach_referee/
│   ├── video/            # RECEPÇÃO DE VÍDEO
│   │   ├── base.py           contrato VideoSource + CameraConfig
│   │   ├── opencv_source.py  USB, IP, RTSP, arquivo
│   │   ├── synthetic.py      quadra simulada com bola (testes sem câmera)
│   │   ├── factory.py        registro de tipos de câmera (plug-in)
│   │   ├── health.py         qualidade de imagem (escura, estourada, desfocada)
│   │   └── manager.py        thread de captura, FPS, perda de sinal, reconexão
│   ├── court/            # IDENTIFICAÇÃO DA POSIÇÃO NA QUADRA
│   │   ├── geometry.py       homografia (DLT normalizado), convexidade
│   │   ├── camera.py         câmera 3D tirada da homografia; ajuste balístico 3D
│   │   └── model.py          calibração, imagem↔quadra, dentro/fora
│   ├── vision/           # DETECÇÃO E RASTREAMENTO (Fase 2); CONTATO (Fase 3)
│   │   ├── interfaces.py     contratos BallDetector, Tracker, ContactDetector
│   │   ├── detector_classic.py  subtração de fundo (MOG2) + formato + tamanho
│   │   ├── onnx_detector.py  YOLO em ONNX (opcional) + decodificação testável
│   │   ├── factory.py        escolhe o detector pelas configurações
│   │   ├── tracker.py        Kalman, oclusão, manobras, confirmação, fim do lance
│   │   ├── contact.py        detecção do contato com a areia (Fase 3)
│   │   ├── contact_log.py    registro dos contatos, imagens e vereditos
│   │   ├── trajectories.py   registro JSON/CSV por lance
│   │   ├── overlay.py        desenho da análise no vídeo
│   │   └── pipeline.py       thread de análise, relógio dos quadros, recortes
│   ├── referee/          # ARBITRAGEM (Fase 4)
│   │   └── engine.py         rali, saque, toques, decisão (lado que pontua)
│   ├── recording/        # GRAVAÇÃO
│   │   └── clips.py          clipes AVI/MJPG para o conjunto de dados
│   ├── tools/            # FERRAMENTAS DE LINHA DE COMANDO
│   │   ├── evaluate.py       precisão contra a simulação (verdade conhecida)
│   │   └── analyze_video.py  análise offline de um vídeo gravado
│   ├── scoring/          # REGRAS DE PONTUAÇÃO
│   │   ├── rules.py          regras configuráveis + predefinições
│   │   └── match.py          placar por eventos, revisões, correções
│   ├── storage/          # ARMAZENAMENTO
│   │   ├── json_store.py     escrita atômica
│   │   └── repositories.py   configurações, quadras, partidas
│   ├── api/              # SERVIDOR (HTTP, WebSocket, MJPEG)
│   │   ├── app.py, state.py, routes_*.py
│   └── web/              # INTERFACE
│       ├── index.html, css/, js/views/*.js
├── tests/                # testes automatizados
├── docs/                 # esta documentação
├── .devcontainer/        # ambiente Cloud (Codespaces)
└── .github/workflows/    # CI
```

Para adicionar um modelo de câmera novo:

```python
from beach_referee.video import register_source
register_source("minha_camera", lambda cfg: MinhaCameraSource(cfg.source))
```

## 4. Fluxo de dados (completo, a partir da Fase 4)

```
CameraManager ──Frame──▶ BallDetector ──▶ Tracker ──▶ ContactDetector ──ContactEvent──▶
   RefereeEngine (rali, saque, último toque) ──RefereeDecision (lado)──▶
   AppState: lado → equipe (placar, com trocas) ──▶ Match.submit_decision(event_id, confiança)
        ├── modo automático e confiança ≥ limiar → ponto no placar
        └── modo assistido, ou confiança < limiar → "Revisões pendentes" (operador decide)
```

Decisões importantes já implementadas:

- **Placar por eventos:** cada ponto é um evento. Corrigir ou anular recalcula o
  placar inteiro, então sets, saque, trocas de lado e o fim da partida ficam
  sempre consistentes.
- **Idempotência:** cada contato detectado tem um ID. O mesmo ID nunca pontua duas vezes.
- **Revisão humana:** lances abaixo do limiar de confiança (padrão 85%) não alteram
  o placar sozinhos.
- **Bola na linha = dentro:** as dimensões são medidas pela borda externa das
  linhas. A decisão usa a distância do ponto de contato até a borda e um raio de
  contato configurável (`DEFAULT_CONTACT_RADIUS`). Lances a poucos centímetros da
  linha são marcados como `near_line`, para revisão.
- **Incerteza física:** `meters_per_pixel_at()` informa a resolução local. Em 1080p,
  na linha de fundo distante, cada pixel pode valer de 2 a 4 cm. Por isso lances
  muito próximos da linha devem ir para revisão.

## 4.1 Visão computacional (Fase 2)

```
CameraManager ─(listener, não bloqueia)─▶ fila (4 quadros, descarta o mais antigo)
   └─▶ thread de análise: BallDetector ─▶ BallTracker ─▶ ContactDetector ─▶ ContactLog
                                     │                └─▶ TrajectoryRecorder
                                     └─▶ estado para o vídeo/WebSocket
```

- **Detector clássico:** MOG2 aprende a areia, a rede e as linhas paradas. Sobram
  objetos em movimento, e cada mancha passa por filtros de área, proporção,
  preenchimento circular e retangularidade (descarta braços e troncos). O
  tamanho aceito vem da calibração: 0,21 m de diâmetro convertido em pixels em
  vários pontos da quadra. Sombras do MOG2 são ignoradas.
- **Rastreador:** Kalman com aceleração constante na imagem (a gravidade vira uma
  aceleração quase constante na vista lateral). Uma trajetória só é confirmada
  depois de ~0,07 s de movimento rápido, coerente e maior que 2,5 diâmetros. Isso
  rejeita cabeças, mãos e tremores. Mudanças bruscas (toque, ressalto) abrem uma
  hipótese que precisa de 3 pontos consistentes antes de substituir a trajetória.
  Durante oclusões a posição é **prevista** (marcada como measured=false), e a
  reaquisição só ocorre muito perto da previsão. Os parâmetros escalam com a
  resolução, então valem para 720p e 1080p, a 30 ou 60 fps.
- **Fim do lance:** sem medição por 0,35 s, ou com a bola parada por 0,3 s, a
  trajetória é encerrada, a cauda lenta é cortada e o lance é salvo se tiver 8 ou
  mais pontos medidos.
- **Medição:** `tools/evaluate.py` compara cada quadro com a posição exata da bola
  na simulação (`SyntheticSource.last_truth`) e conta quadros em que a trajetória
  está sobre outro objeto.

## 4.2 Contato com a areia (Fase 3)

**Câmera 3D a partir da quadra.** A homografia do chão `H = K·[r1 r2 t]` contém a
câmera. Supondo centro óptico no meio da imagem e pixels quadrados, as condições
`r1·r2 = 0` e `|r1| = |r2|` dão a distância focal (mínimos quadrados em `1/f²`). Daí
saem a rotação, a translação e a posição da câmera (`court/camera.py`). Calibrações
impossíveis (focal absurda, câmera abaixo do chão) são recusadas, e o sistema volta a
usar só a homografia.

**Trajetória física.** Com a câmera conhecida, os últimos ~0,4 s antes do candidato
são ajustados a uma trajetória 3D com gravidade e arrasto do ar. Primeiro um mínimo
quadrado linear (sem arrasto), depois Gauss-Newton com arrasto (`k ≈ 0,036/m`). A
gravidade, em m/s², fixa a escala ao longo do raio de visão. É ela que permite medir a
altura com uma câmera só.

**Candidatos** (`vision/contact.py`), sempre sobre a posição detectada (sem o Kalman,
que suaviza justamente a quebra):
- *kink*: o ponto seguinte foge da parábola ajustada antes dele (≥ ~45% do raio);
- *gap*: a bola some e reaparece longe da previsão;
- *lost*: a trajetória termina descendo (bola escondida no quique);
- detecções "órfãs": a bola quica devagar e o rastreador não confirma a nova
  trajetória. Essas detecções também contam como evidência.

**Decisão.** Exige descida (vz ≤ −1,5 m/s, ou ≥ 120 px/s na imagem sem câmera 3D).
Rejeita como toque de jogador quando a bola sai rápido (rebote > 75% da velocidade de
chegada) ou quando a altura do contato passa de 0,6 m. O instante vem da interseção
das curvas antes/depois. Se o quique não foi visto, vem do momento em que o ajuste 3D
passa pela altura do raio da bola. O ponto na quadra é o raio da câmera cortando o
plano z = 0,105 m. Sem câmera 3D, é a base da bola pela homografia.

**Incerteza e confiança.** A margem de erro é uma covariância 2×2 no chão: ~1,5 px
de erro de detecção e erro do instante (1/8 de quadro se visto, meio quadro se
extrapolado), mais a discordância entre os dois métodos quando extrapolado. Tudo é
propagado pelo jacobiano imagem→quadra e projetado na direção perpendicular à linha
mais próxima (é ela que decide dentro/fora). A confiança parte de 1 e é multiplicada
por fatores nomeados (`rebote`, `altura`, `observacao`, `ajuste`, `pontos`,
`fora-da-area`), gravados no evento para auditoria.

**Relógio dos quadros.** O ajuste físico depende de instantes corretos. Arquivo e
simulação usam o tempo do próprio vídeo (`Frame.media_ts`). Câmera ao vivo usa
`FrameClock`: reta instante × número do quadro sobre os últimos 3 s, que remove a
variação do relógio do sistema (até ~15 ms no Windows) e reinicia em saltos.

**Registro e revisão.** `ContactLog` grava `data/contacts/contacts.jsonl` (últimos
500) e uma imagem por contato. A imagem tem 3 recortes em resolução cheia (antes/no/
depois), com as linhas da quadra e o ponto estimado. Lances com confiança < limiar
(padrão 85%) ou `near_line` ficam como "a revisar". O veredito do operador (dentro,
fora, não foi contato) mede a taxa de acerto real.

**API:** `GET /api/vision/contacts`, `GET /api/vision/contacts/{id}` (e `/snapshot`),
`PUT /api/vision/contacts/{id}/verdict`, `DELETE /api/vision/contacts`. A calibração
(`/api/court`) passou a devolver `camera_model`.

## 4.3 Arbitragem (Fase 4)

**Toques.** O rastreador marca cada quebra da trajetória (toque, quique) como manobra.
`RefereeEngine` pega os primeiros 0,3 s de cada trecho e ajusta a trajetória 3D (o
mesmo ajuste com gravidade e arrasto da Fase 3). Recuando meio quadro, obtém o
**toque**: posição (de que lado da rede), altura e velocidade. Trecho que começa abaixo
de 0,2 m é quique, não toque.

**Saque e rali.** Saque = toque atrás da linha de fundo (com 0,5 m de folga), a 1,8 m
ou mais e com velocidade em direção à rede ≥ 9 m/s. O saque abre o rali; o primeiro
contato com a areia dentro do rali o encerra com uma decisão. Contato fora de rali é
ignorado e registrado (é assim que a devolução da bola ao sacador não vira ponto). O
rali também termina sem decisão se a bola some por 1,5 s ou passa de 40 s. Sem câmera
3D não há saque: vale só um intervalo de 6 s depois de cada decisão.

**Decisão por lado.** Dentro → perde o lado onde a bola caiu. Fora → perde o lado do
último toque antes do contato. O motor só fala em *esquerda/direita na imagem*;
`AppState` converte para equipe usando `Match.state()["sides"]`, o que já inclui as
trocas de lado. O placar também informa o lado de quem deveria sacar. Se o saque
visto vier do outro lado, a decisão perde confiança (`saque-x-placar`): ou o placar
está errado, ou o sistema viu algo que não foi saque.

**Modos.** `referee_mode` nas configurações: `off`, `assist` (padrão) e `auto`. No
modo assistido, `Match.submit_decision(..., force_review=True)` cria uma revisão com
equipe sugerida, e o operador confirma com um toque. Toda decisão é registrada
(`AppState.decisions`) com o resultado: marcado, em revisão, não aplicado (partida
pausada, sem partida, modo desligado). O contato correspondente recebe a decisão
(`ContactLog.annotate`). Ponto marcado à mão encerra o rali em andamento.

**Rastreador e a bola devolvida.** Uma trajetória parada (bola caída, cabeça) ou
perdida impedia que a bola nova fosse rastreada. Agora, enquanto há trajetória, a busca
por candidatas continua em paralelo. Se a trajetória atual está lenta, ou perdida e a
candidata está longe da previsão (> 10 raios), a candidata que se move como bola
assume.

**API:** `GET /api/referee` (estado, modo, histórico), `PUT /api/referee/config`
(`{"mode": "off"|"assist"|"auto"}`), `POST /api/referee/rally` (rali começou),
`POST /api/referee/rally/end`. O `/api/vision/status` (e o WebSocket) traz `referee`.

## 4.4 Validação (Fase 5)

```
vídeo ──► analyze_video_for_report ──► contatos, decisões, eventos do árbitro, quadros rastreados
                                                   │
anotação (JSON, tela Validação) ──────────────► compare() ──► relatório (JSON + Markdown)
```

- `validation/annotations.py`: formato `beach-referee-annotations` v1. Eventos `serve`,
  `touch`, `ground` (u, v = centro da bola; `rally` falso para bola fora de jogo; `call`
  opcional) e `rally_end` (`winner_side`, `reason`: in/out/fault/other). Lados sempre
  "na imagem", como no resto do sistema.
- `validation/report.py`: roda o pipeline completo quadro a quadro (com o mesmo
  `RefereeEngine`, que agora tem `event_sink` para registrar todos os eventos) e
  compara: quique ↔ contato (±0,25 s), fim de rali ↔ decisão (±0,6 s), saque ↔ saque
  visto (±0,35 s). Ralis cujo saque cai no primeiro segundo (aprendizado do fundo) ficam
  de fora. Faltas sem quique não entram na conta de acerto.
- `validation/library.py`: pastas `data/videos`, `data/annotations`, `data/reports`;
  leitor com quadro exato (avança em sequência; reposiciona e volta ao quadro-chave
  quando precisa); relatório em thread com progresso e cancelamento.
- `api/routes_validation.py`: `/api/validation/...` (lista, quadro JPEG, envio do vídeo
  como corpo bruto sem formulário, anotação, linhas da quadra, relatório, vídeo da simulação).
- Simulação com perturbações (`video/synthetic.py`, `STRESS_OPTIONS`): luz, contraluz,
  borrão, compressão + ruído, quadros repetidos, tremor (o gabarito acompanha a imagem),
  pessoas e outra bola, jogadas difíceis (saque por baixo, toque leve, efeito Magnus).
- Arbitragem: decisão confirmada 0,45 s depois do contato (`confirm_s`): se a bola subiu
  mais de 0,8 m nesse tempo, era toque e não quique (veto). Para bola fora, a queda prevista
  a partir do último toque é comparada com a real: diferença grande = toque não visto.

## 4.5 Acesso e replay (Fase 6)

- `api/auth.py` + `api/routes_auth.py`: senha opcional. Hash PBKDF2-SHA256 (240 mil
  iterações, sal de 16 bytes) em `data/auth.json`, separado das configurações. Sessão =
  cookie HttpOnly/SameSite=Strict `exp.nonce.HMAC(chave)`; a chave muda ao trocar ou remover
  a senha. Um middleware HTTP devolve 401 para `/api/*` (exceto saúde e login) sem sessão;
  o WebSocket fecha com 4401. A página e os arquivos estáticos ficam públicos (a tela de login
  é a própria interface).
- `recording/replay.py`: `ReplayBuffer` é mais um ouvinte de quadros da câmera. Uma thread
  própria reduz (até 1280 px) e codifica em JPEG; a fila é curta e descarta quadros em vez
  de atrasar a captura. `request(seq do contato)` vira pendente até chegarem os quadros de
  depois; então o trecho é gravado como `replay-<id>.jpgs` (JPEGs concatenados) + `.json`
  (deslocamentos, seq, instante, quadro e ponto do contato). Mantém os 300 mais recentes.
  O AVI é gerado só quando alguém baixa.
- A decisão da arbitragem leva `replay_id` nas evidências (revisão, ponto e última decisão).

## 5. Limitações técnicas conhecidas (para as próximas fases)

1. **Uma câmera lateral mede profundidade mal.** A altura vem do ajuste físico
   (gravidade), e o erro de profundidade é ampliado por 1/tan(ângulo de visão para
   baixo). Câmera a 4,5 m e 10 m da lateral: um erro de altura de 10 cm vira ~25 cm
   em profundidade. O ponto do quique visto usa o raio da câmera e é bem melhor
   (centímetros, na simulação). Para nível profissional, considerar uma 2ª câmera
   (já suportada pela arquitetura modular).
2. **60 fps:** a 60 km/h a bola anda cerca de 28 cm entre quadros. A 30 fps, cerca de 56 cm.
   O instante exato do contato precisa ser interpolado pela trajetória.
3. **Lente:** distorção grande-angular invalida a homografia linear. É preciso
   calibrar a lente (tabuleiro de xadrez, `cv2.calibrateCamera`).
4. **Efeito na bola e vento** não são modelados no ajuste 3D (só gravidade e arrasto).
   Saques com muito giro podem ter a altura estimada errada; a quebra na imagem
   continua sendo detectada.
5. **Arbitragem só por quiques:** faltas sem contato com a areia (rede, 4 toques,
   antena, condução) não são vistas. Toques leves (bloqueio que raspa) quase não
   quebram a trajetória e podem não ser registrados como último toque.
6. **Simulação ≠ realidade:** a simulação tem fundo uniforme, iluminação constante
   e bola de cor contrastante. Os números da Fase 2 são um teto, não uma promessa.
   O próximo passo de precisão é gravar clipes reais, medir o detector clássico
   neles e treinar um YOLO pequeno com essas imagens.
