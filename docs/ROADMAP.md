# Roteiro por fases (entregas pequenas e testáveis)

## ✅ Fase 1 – Estrutura inicial (concluída)
- [x] Projeto, módulos e CI
- [x] Interface web (início, partida, câmera, quadra, histórico, configurações)
- [x] Conexão com câmera (USB, IP, RTSP, arquivo, simulação) e avisos de sinal/qualidade
- [x] Vídeo ao vivo com sobreposição da quadra
- [x] Placar manual com regras oficiais, correções e histórico
- [x] Configuração da quadra com homografia e modo de teste

## ✅ Fase 2 – Visão computacional (concluída na simulação; falta validar em vídeo real)
- [x] 2a. Gravação de clipes (tela Análise) e análise offline de vídeos (`tools/analyze_video`)
- [x] 2b. Detector clássico (MOG2 + formato + tamanho esperado pela quadra)
- [x] 2c. Rastreador Kalman (aceleração constante) com velocidade, direção, previsão,
      oclusão, toques/ressaltos como manobra e rejeição de cabeças/mãos
- [x] 2d. Trajetórias em JSON/CSV e desenho no vídeo
- [~] 2e. Adaptador YOLO/ONNX pronto e testado na decodificação; **modelo treinado com
      imagens reais ainda não existe** (depende dos clipes da 2a)

Resultado na simulação (`python -m beach_referee.tools.evaluate`; simulação física da
Fase 3, 38 s, 6 ralis com jogadores, oclusões e manchetes rentes ao chão; mede só os
quadros com a bola em voo):

| Vídeo | Rastreada | Erro p95 | Oclusões recuperadas | Quadros em objeto errado | ms/quadro |
|---|---|---|---|---|---|
| 1280×720 @ 30 | 99,7% | 0,41 px | 100% | 0 | ~19 |
| 1920×1080 @ 30 | 99,7% | 0,76 px | 100% | 0 | ~25 |
| 1920×1080 @ 60 | 99,7% | 0,62 px | 100% | 0 | ~23 |

(ms/quadro inclui desenhar a simulação, ~7–11 ms.)

Critério de aceite na simulação (erro < 5 px em 95% dos quadros): **atingido**.
Em vídeo real: **ainda não medido**. A simulação é muito mais fácil que a quadra real.

Plano original, para referência:
1. **2a. Ferramenta de gravação de clipes e anotação.** Gravar trechos da câmera
   para formar o conjunto de dados, e carregar vídeos de partidas.
2. **2b. Detector clássico de referência** (subtração de fundo + cor + formato)
   implementando `BallDetector`. Medido contra a simulação com posição exata conhecida.
3. **2c. Rastreador** (Kalman) implementando `Tracker`: velocidade, direção,
   previsão e recuperação após oclusão.
4. **2d. Registro de trajetórias** (JSON/CSV por lance) e desenho da trajetória no vídeo.
5. **2e. Detector YOLO em ONNX** treinado com imagens reais, comparado ao 2b.

Critério de aceite: na simulação, erro de posição < 5 px em 95% dos quadros. Em
vídeos reais, a taxa de detecção é medida e documentada.

## ✅ Fase 3 – Detecção de contato (concluída na simulação; falta validar em vídeo real)
- [x] 3a. Câmera 3D estimada a partir da calibração da quadra (focal, altura, posição)
- [x] 3b. Ajuste físico da trajetória em 3D com uma câmera (gravidade + arrasto do ar)
- [x] 3c. Detecção de descida + quebra brusca (quique, parada ou bola que some)
- [x] 3d. Separação areia x toque de jogador (altura do contato + rebote) e bola rasante
- [x] 3e. Instante e ponto do contato por interseção das curvas antes/depois
- [x] 3f. `ContactEvent` com ID único, confiança, fatores e margem de erro
- [x] 3g. Registro com imagem do contato, revisão humana (veredito) e taxa de acerto
- [ ] 3h. Sombra da bola e areia levantada como evidência extra (adiado: precisa de vídeo real para calibrar)

Resultado na simulação (`python -m beach_referee.tools.evaluate --contacts`, 6 quiques reais e
4 manchetes rentes ao chão):

| Vídeo | Quiques achados | Contatos falsos | Erro do ponto (mediana / máx.) | Erro do instante (mediana) | Dentro/fora certo |
|---|---|---|---|---|---|
| 1280×720 @ 30 | 6/6 | 0 | 2,4 cm / 14 cm | 1,4 ms | 6/6 |
| 1920×1080 @ 30 | 6/6 | 0 | 2,6 cm / 13 cm | 2,0 ms | 6/6 |
| 1920×1080 @ 60 | 6/6 | 0 | 4,3 cm / 16 cm | 2,0 ms | 6/6 |
| 720p30 sem câmera 3D | 6/6 | 2 (conf. < 35%) | 12 cm / 29 cm | 1,7 ms | 6/6 |

Ao vivo (simulação no servidor), 2 dos 6 lances foram para revisão: o quique escondido
por um jogador (confiança 44%) e a bola a 3 cm da linha distante.
Em vídeo real: **ainda não medido**.

## ✅ Fase 4 – Arbitragem automática (concluída na simulação; falta validar em vídeo real)
- [x] 4a. Rali como máquina de estados (aguardando saque / em jogo / decisão), com tempo-limite
- [x] 4b. Toques extraídos da trajetória (ajuste 3D de cada trecho) e reconhecimento do saque
- [x] 4c. Decisão: dentro = ponto do outro lado; fora = ponto contra o último toque; lado → equipe pelo placar
- [x] 4d. Confiança com fatores (rede, saque × placar, sem câmera 3D) e revisão humana com sugestão
- [x] 4e. Modos desligado / assistido (padrão) / automático; partida pausada não pontua
- [x] 4f. Tela da partida: estado do rali, revisões com imagem, confirmação com Enter, *Rali começou*
- [x] 4g. Rastreador: troca uma trajetória parada ou perdida por outra que se move como bola
      (a devolução da bola ao sacador fazia o rastreador ficar preso no objeto errado)
- [ ] 4h. Faltas sem quique (rede, 4 toques, antena): fora do escopo da visão atual; o operador marca

A simulação passou a ter um ciclo de 63 s: 6 ralis com saque, e entre eles a bola é
**devolvida ao sacador** (lançamento baixo que quica na areia e não pode virar ponto). O
primeiro rali não conta: o saque acontece enquanto o detector ainda aprende o fundo.

Resultado (`python -m beach_referee.tools.evaluate --contacts`):

| Vídeo | Ralis decididos certo | Automáticos | Automáticos errados | Para revisão | Decisões falsas | Latência |
|---|---|---|---|---|---|---|
| 1280×720 @ 30 | 5/5 | 4 | **0** | 1 (conf. 74%) | 0 | ~0,27 s |
| 1920×1080 @ 30 | 5/5 | 4 | **0** | 1 (conf. 78%) | 0 | ~0,27 s |
| 1920×1080 @ 60 | 5/5 | 5 | **0** | 0 | 0 | ~0,25 s |
| 720p30 sem câmera 3D | 1/5 | 0 | **0** | 3 | 5 (todas para revisão) | ~0,25 s |

Todas as devoluções de bola foram ignoradas ("fora de rali"). Sem câmera 3D não há como
reconhecer o saque nem o último toque: tudo vai para revisão, e a calibração da quadra é
obrigatória para a arbitragem.

Rastreamento e contatos no ciclo novo (com as devoluções, que são mais difíceis: lançamento
saindo de perto de um jogador, quique lento perto da linha de fundo):

| Vídeo | Rastreada | Quadros em objeto errado | Quiques achados | Contatos falsos | Erro do ponto (mediana / máx.) |
|---|---|---|---|---|---|
| 1280×720 @ 30 | 98,3% | 3 | 11/12 | 0 | 2,9 cm / 23 cm |
| 1920×1080 @ 30 | 98,3% | 3 | 11/12 | 0 | 2,6 cm / 19 cm |
| 1920×1080 @ 60 | 97,4% | 0 | 11/12 | 0 | 1,7 cm / 42 cm |

O quique perdido é sempre o de uma devolução (bola lenta, escondida pelo jogador), que
não decide ponto. Ao vivo (servidor com a simulação), no modo automático, o ponto claro
entrou sozinho no placar e os lances com saque diferente do placar foram para revisão.
Em vídeo real: **ainda não medido**.

## 🔶 Fase 5 – Validação (em andamento: ferramentas prontas, falta vídeo real)
- [x] 5a. Formato de anotação (`validation/annotations.py`) e tela **Validação**: vídeos,
      quadro exato, anotação de quique / saque / toque / fim de rali, salvamento automático
- [x] 5a. Relatório de precisão (sistema inteiro × anotação), na tela e em `tools.validate`
- [x] 5a. Vídeo da simulação com gabarito exato (`tools.export_synthetic` e botão na tela)
- [x] 5a. [Guia de gravação](GRAVACAO.md): posição, altura, 60 fps, obturador, condições
- [x] 5b. Simulação com perturbações (`--stress`) e teste de estresse (`tools.stress`)
- [x] 5b. Correções que o estresse mostrou: veto de contato quando a bola sobe logo depois
      (defesa rente à areia lida como quique gerava **ponto automático errado** com compressão),
      fator `toque-nao-visto` (bloqueio que raspa) e `perto-da-linha`
- [ ] 5c. (Opcional) vídeos públicos de câmera fixa, se existirem com licença adequada
- [ ] 5d. **Gravar e anotar vídeos de quadra real** e publicar o relatório (≥ 200 fins de rali,
      3 condições de luz, 2 quadras) antes de confiar no modo automático
- [ ] 5e. Ajustar limiares e o detector com o que os vídeos reais mostrarem (provável: modelo
      treinado para a bola de praia)

Teste de estresse (`python -m beach_referee.tools.stress`, 1280×720 a 30 fps, um ciclo de
63 s por perturbação; "Jogadas difíceis" acrescenta 3 ralis: saque por baixo, bloqueio que
raspa e saque com efeito):

| Perturbação | Rastreada | Objeto errado | Quiques | Falsos | Erro ponto med/máx (cm) | Ralis certos | Auto errados | Revisão | Sem decisão | Diagnóstico |
|---|---|---|---|---|---|---|---|---|---|---|
| Sem perturbação | 98.2% | 3 | 11/12 | 0 | 3 / 22 | 5/5 | 0 | 1 | 0 | ok |
| Bola quase da cor da areia | 98.2% | 3 | 12/12 | 0 | 4 / 48 | 5/5 | 0 | 1 | 0 | ok |
| Luz variando (nuvens) | 98.0% | 11 | 12/12 | 1 | 2 / 13 | 4/5 | 0 | 0 | 1 | segue objeto errado, contatos falsos, ralis sem decisão |
| Sol de frente (contraluz) | 98.5% | 0 | 11/12 | 1 | 2 / 19 | 5/5 | 0 | 0 | 0 | contatos falsos |
| Bola borrada pelo movimento | 97.6% | 3 | 10/12 | 0 | 2 / 14 | 5/5 | 0 | 0 | 0 | perde quiques |
| Ruído + compressão forte | 97.8% | 12 | 9/12 | 1 | 4 / 56 | 5/5 | 0 | 3 | 0 | segue objeto errado, perde quiques, contatos falsos, muita revisão |
| Quadros repetidos | 96.9% | 16 | 10/12 | 0 | 3 / 22 | 5/5 | 0 | 1 | 0 | segue objeto errado, perde quiques |
| Câmera tremendo (vento) | 97.0% | 3 | 10/12 | 0 | 10 / 132 | 5/5 | 0 | 4 | 0 | perde quiques, muita revisão |
| Pessoas e outra bola ao fundo | 97.8% | 9 | 11/12 | 0 | 3 / 22 | 5/5 | 0 | 1 | 0 | ok |
| Jogadas difíceis | 98.5% | 5 | 16/18 | 1 | 3 / 22 | 5/8 | 0 | 2 | 2 | contatos falsos, ralis sem decisão |
| Todas juntas | 0.0% | 417 | 2/18 | 8 | 1063 / 1753 | 0/8 | 0 | 0 | 8 | rastreamento cai, segue objeto errado, perde quiques, contatos falsos, ralis sem decisão |

Leitura: **nenhum ponto automático errado** em nenhuma linha. Os problemas aparecem como
ralis sem decisão ou revisões, que são as falhas seguras. "Todas juntas" é um caso extremo
(bola quase invisível): o rastreamento cai e o sistema simplesmente não decide. Nos ralis
difíceis, o bloqueio que raspa recebe a sugestão errada, mas com 40% (revisão); os dois saques
especiais ficam sem decisão.

Antes das correções da 5b, "Ruído + compressão forte" dava **1 ponto automático errado**
(uma defesa a 35 cm da areia lida como quique com confiança 85%).

Relatório de ponta a ponta no vídeo MP4 exportado da simulação (com a compressão do
codificador): 5/5 ralis certos (4 automáticos, 1 revisão por bola na linha), 0 automáticos
errados, 11/12 quiques, erro mediano de 5 cm, 6/6 saques, decisão ~0,47 s depois do quique.

## 🔶 Fase 6 – Produto final (em andamento)
- [x] 6a. Senha de acesso ao painel: login, sessão assinada, bloqueio por tentativas, API,
      vídeo e WebSocket protegidos, `--set-password` / `--clear-password`
- [x] 6b. Replay do lance: buffer dos últimos segundos, vídeo de cada decisão (antes e depois),
      tocador em câmera lenta / quadro a quadro, download, *Replay agora*
- [ ] 6c. Gravação da partida inteira (os 3 modos: só análise / análise + gravação / gravar e
      analisar depois) e exportação de trechos
- [ ] 6d. HTTPS local (certificado próprio) e usuários com papéis (operador × espectador)
- [ ] 6e. Otimização (GPU, TensorRT, Core ML), instalador (Windows/Linux), início automático
- [ ] 6f. Melhorias de interface (modo tablet, placar para telão)
