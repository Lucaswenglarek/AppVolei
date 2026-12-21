# Beach Referee AI

Sistema de arbitragem automática para vôlei de praia com câmera independente na
lateral da quadra, processamento **100% local** e **sem APIs pagas de IA**.

> **Novo (interface):** menu lateral agrupado, tela inicial com *Para começar* (o que falta
> configurar), contador de lances em revisão no menu e no título da aba, revisões mais
> legíveis (fatores em linguagem de quadra, barra de confiança, *Descartar todas*), filtro
> dos contatos na *Análise* e janela de atalhos (tecla `?`). O servidor agora atende **só
> este computador** por padrão; `--lan` abre para a rede.
>
> **Fase 6, parte 1:** senha de acesso ao painel e **replay do lance** (os segundos
> antes e depois de cada decisão, em câmera lenta, na tela da partida).
>
> **Fase 5 (validação), parte 1.** Já existem as ferramentas para
> **medir** o sistema em vídeo real (tela de anotação + relatório de precisão) e um
> **teste de estresse** na simulação (luz, contraluz, compressão, tremor, borrão,
> pessoas ao fundo, jogadas difíceis). Ainda **falta gravar e anotar vídeos de quadra
> real** (veja o [guia de gravação](docs/GRAVACAO.md)).
>
> **Fase 4 (arbitragem automática).** O sistema rastreia a bola,
> detecta cada quique na areia, **reconhece o saque, acompanha o rali e decide de
> quem é o ponto** (bola dentro: ponto do outro lado; bola fora: ponto contra quem
> tocou por último). O modo padrão é **assistido**: cada decisão aparece como
> sugestão, com imagem, motivo e confiança, e o operador confirma com um toque. No
> modo automático só as decisões com confiança alta vão direto ao placar; as
> duvidosas vão para revisão humana. Os números de precisão abaixo vêm da
> **simulação**; em quadra real ainda não foram medidos. Nenhuma decisão
> automática deve ser considerada confiável antes da validação em quadras reais (Fase 5).

## O que a Fase 6 acrescenta (parte 1)

| Área | Funcionalidade |
|---|---|
| Contas | Com a senha do painel definida, qualquer pessoa com o endereço cria conta (usuário e senha). A conta cria partidas (com vídeo ou só placar), convida e vê só as próprias, com os vídeos; nem o administrador as abre pelo site; câmera, quadra e configurações seguem só com o administrador: uma conta marcada como tal ou o usuário `Lucaswenglarek` com a senha do painel. Em *Configurações → Contas*: tornar administrador, bloquear, trocar senha, excluir e fechar o cadastro. Uma partida por vez. Dados em `data/users.json` (senha só como hash). |
| Senha do painel | Em *Configurações → Acesso ao painel*. Com senha, a API, o vídeo, as imagens e o canal em tempo real exigem login; a tela de login aparece sozinha e o botão *Sair* encerra a sessão. Senha guardada só como hash (PBKDF2 com sal) em `data/auth.json`; sessão em cookie assinado (30 dias); trocar a senha derruba as outras sessões; 5 tentativas erradas em 1 min bloqueiam o endereço por 60 s. Esqueceu: `python -m beach_referee --clear-password`. |
| Replay do lance | Os últimos 8 s da câmera ficam em memória (JPEG, ~30 MB em 720p). Cada decisão salva 3 s antes e 1,5 s depois do quique. Botão *▶ Replay* nas revisões, na última decisão e no histórico de pontos: câmera lenta (até 0,1×), quadro a quadro (← →), salto ao contato (C), círculo onde o sistema viu o quique, download em vídeo (AVI). *⟲ Replay agora* salva os últimos segundos sob demanda. Desliga em *Configurações*. |

## O que a Fase 5 acrescentou

| Área | Funcionalidade |
|---|---|
| Tela *Validação* | Lista os vídeos (enviados, copiados para `data/videos` ou clipes gravados). Anotação **quadro a quadro**: quique (clique no centro da bola), saque, toque (lado pela posição em relação à rede), fim de rali (quem pontuou e motivo: dentro, fora, falta). Atalhos de teclado, linha do tempo com os ralis e salvamento automático. |
| Relatório de precisão | Roda o sistema inteiro no vídeo (detecção, contatos, arbitragem) e compara com a anotação: **pontos automáticos errados**, ralis decididos certo, revisões, quiques achados/falsos, erro do ponto (cm), dentro/fora, saques reconhecidos, bola rastreada nos ralis e atraso da decisão. Clicar numa linha leva ao lance; o que o sistema viu aparece sobre o vídeo. Baixa em Markdown. |
| Vídeo da simulação com gabarito | Grava um vídeo da simulação (com ou sem perturbação) e a anotação exata, para conhecer a tela e testar a cadeia sem vídeo real. |
| Teste de estresse | A simulação ganhou 9 perturbações realistas (`--stress`) e o comando `tools.stress` gera uma tabela de diagnóstico por perturbação. |
| Arbitragem mais segura | Contato só vira decisão depois de 0,45 s: se a bola **subiu** logo depois (defesa rente à areia), o contato é descartado. Bola fora que cai longe de onde o último toque mandava (toque não visto, ex.: bloqueio) e bola colada na linha (`perto-da-linha`) vão para revisão. |

## O que a Fase 4 acrescentou

| Área | Funcionalidade |
|---|---|
| Rali | Máquina de estados *aguardando saque → rali em jogo → decisão*. Só contatos dentro de um rali viram ponto: a bola devolvida ao sacador e quicando entre os ralis é ignorada. O rali termina sem decisão se a bola some por 1,5 s (o operador marca o ponto). |
| Saque e toques | Cada trecho da trajetória entre duas quebras é ajustado em 3D. O início do trecho é o **toque**: lado da rede, altura e velocidade. Saque = toque atrás da linha de fundo, acima de 1,8 m e rápido em direção à rede. Botão *Rali começou* para quando o saque não for reconhecido. |
| Decisão | Dentro: ponto do lado oposto ao da queda. Fora: ponto contra o lado do último toque. A equipe vem do placar (inclui trocas de lado). `RefereeDecision` com motivo, confiança, fatores e evidências (contato, último toque, rali). |
| Confiança | Parte da confiança do contato e cai com fatores nomeados: `lado-da-queda` (bola caindo embaixo da rede), `lado-do-toque` (toque colado na rede), `saque-x-placar` (o saque visto não é do lado que o placar espera), `sem-camera-3d`. Fora sem último toque conhecido: sem sugestão, só revisão. |
| Modos | *Desligada* (só mostra), *Assistida* (padrão: tudo vira revisão sugerida) e *Automática* (confiança ≥ limiar vai ao placar). Partida pausada ou encerrada nunca recebe pontos automáticos. |
| Tela da partida | Seletor de modo, estado do rali, última decisão, registro de eventos e revisões com imagem do lance, distância da linha, fatores, sugestão e confirmação com **Enter**. A tela *Análise* mostra a decisão de cada contato. |

## O que a Fase 3 acrescentou

| Área | Funcionalidade |
|---|---|
| Câmera em 3D | A partir da calibração da quadra (os mesmos 4 cantos), o sistema estima a **posição, a altura e a lente da câmera**. A tela *Quadra* mostra o resultado e avisa quando a câmera está baixa demais. |
| Trajetória em 3D | Com a câmera estimada, a trajetória na imagem vira uma trajetória física (gravidade + resistência do ar). Isso dá a **altura da bola** em cada momento, o que separa o quique na areia de uma manchete rente ao chão. |
| Detecção de contato | Procura descida seguida de quebra brusca da trajetória (quique ou parada). Estima o **instante e o ponto** do contato pela interseção das curvas antes e depois. Quando a bola some (atrás de um jogador), extrapola a queda e reduz a confiança. |
| Toques x areia | Descarta toques de jogador pela velocidade de saída (rebote) e pela altura do contato. Bola rasante sem quebra de trajetória não gera contato. |
| `ContactEvent` | ID único, instante, ponto na imagem e na quadra, dentro/fora, distância até a linha, margem de erro perpendicular à linha, confiança e os fatores que a reduziram. |
| Revisão | Tela *Análise*: quadra vista de cima com os pontos, lista de contatos com 3 quadros recortados (antes/no/depois) e botões *Dentro / Fora / Não foi contato*. Os vereditos ficam salvos e medem a taxa de acerto. Marcação DENTRO/FORA/REVISAR no vídeo. |

## O que a Fase 2 acrescentou

| Área | Funcionalidade |
|---|---|
| Detecção da bola | Detector clássico (sem rede neural): subtração de fundo, formato redondo e tamanho esperado calculado pela calibração da quadra. Adaptador para **YOLO em ONNX** (opcional, `pip install -e ".[onnx]"`). |
| Rastreamento | Filtro de Kalman: posição, velocidade, direção e posição prevista. Continua durante oclusões curtas (bola atrás de um jogador), aceita toques e ressaltos e ignora cabeças, mãos e objetos parados. |
| Trajetórias | Cada lance vira um arquivo JSON (e CSV para baixar) em `data/trajectories`. Desenho da trajetória no vídeo e gráfico na tela *Análise*. |
| Clipes | Gravação dos quadros originais (AVI/MJPG) em `data/clips`, para formar o conjunto de dados e reanalisar depois (*Analisar* reproduz o clipe como se fosse a câmera). |
| Ferramentas | `tools.evaluate` mede a precisão contra a simulação (posição exata conhecida). `tools.analyze_video` analisa qualquer vídeo gravado e gera trajetórias e um vídeo anotado. |

## O que a Fase 1 entrega

| Área | Funcionalidade |
|---|---|
| Câmera | Webcam USB, câmera IP (HTTP/MJPEG), RTSP (segurança), arquivo de vídeo e **simulação** (para testar sem câmera). Reconexão automática, aviso de câmera desconectada, perda de sinal, resolução/FPS baixos e imagem escura, estourada ou desfocada. |
| Vídeo ao vivo | Transmissão MJPEG de baixa latência para o navegador, com as linhas da quadra sobrepostas. |
| Quadra | Marcação dos 4 cantos e da rede sobre a imagem, cálculo da homografia (perspectiva), erro de reprojeção, modo de teste (clique → posição em metros + dentro/fora) e configurações salvas. |
| Placar | Regras oficiais (21/21/15, vantagem de 2, troca de lado a cada 7/5), saque, set point/match point, desfazer, corrigir ou anular qualquer ponto, pausar, encerrar, reiniciar, atalhos de teclado. |
| Arbitragem (preparada) | Entrada para decisões automáticas com **revisão humana obrigatória quando a confiança é baixa** e proteção contra contar o mesmo lance duas vezes. |
| Histórico | Partidas salvas em disco, retomada automática após queda de energia, relatório CSV. |

## Como executar

**Windows:** dê dois cliques em `iniciar-windows.bat`. Para os outros sistemas, ou manualmente:

Requisitos: Python 3.10+ (Windows, Linux ou macOS; também roda no GitHub Codespaces).

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
python -m beach_referee --port 8000
```

Abra **http://localhost:8000**. Por padrão só este computador acessa o painel. Para
usar um tablet ou celular da mesma rede como painel de controle, defina uma senha e rode
`python -m beach_referee --lan` (equivale a `--host 0.0.0.0`); os outros aparelhos acessam
por `http://IP-DO-COMPUTADOR:8000`.

Para acessar de qualquer lugar pelo navegador, com HTTPS e senha, veja o
[guia do Tailscale](docs/TAILSCALE.md).

Na interface, a tecla `?` mostra todos os atalhos de teclado.

Na primeira execução a câmera de **simulação** é conectada automaticamente,
então a interface funciona sem nenhum equipamento.

### No Cloud (GitHub Codespaces)
1. Envie o projeto para um repositório GitHub e abra em *Code → Codespaces*.
2. O ambiente instala tudo sozinho (`.devcontainer/`).
3. Rode `python -m beach_referee` e abra a porta 8000 encaminhada (o encaminhamento do
   Codespaces funciona com o padrão `127.0.0.1`).

No Codespaces não há câmera física: use a **simulação** ou um **arquivo de
vídeo** enviado ao Codespace (tipo "Arquivo de vídeo"). Testes com câmera real
exigem rodar o servidor num computador local junto da quadra.

## Como testar

Senha do painel (recomendado antes de abrir o painel para outros aparelhos):

```bash
python -m beach_referee --set-password     # ou em Configurações → Acesso ao painel
python -m beach_referee --clear-password   # se esquecer a senha
```

```bash
pytest          # todos os testes (unidade, API, simulação, estresse, validação)
pytest -m "not slow"   # sem os testes de desempenho na simulação (mais rápido)
ruff check src tests

# Precisão na simulação (rastreamento + contatos + arbitragem; resultado em JSON)
python -m beach_referee.tools.evaluate --contacts
python -m beach_referee.tools.evaluate --width 1920 --height 1080 --fps 60
python -m beach_referee.tools.evaluate --no-camera-3d      # só homografia, para comparar

# Teste de estresse: cada perturbação da simulação separada (tabela em Markdown)
python -m beach_referee.tools.stress --out estresse.md
python -m beach_referee.tools.stress --only compression,shake
python -m beach_referee.tools.evaluate --contacts --stress lighting,glare

# Fase 5: vídeo da simulação + anotação exata, e o relatório de precisão sobre ele
python -m beach_referee.tools.export_synthetic saida/ --stress compression
python -m beach_referee.tools.validate saida/simulacao-compression.mp4 \
    --annotations saida/simulacao-compression.json --court saida/simulacao-compression.court.json

# Analisar um vídeo gravado (de uma partida real, por exemplo)
python -m beach_referee.tools.analyze_video partida.mp4 --court data/courts/<quadra>.json \
    --out resultados/ --annotated anotado.avi
```

O GitHub Actions (`.github/workflows/ci.yml`) roda lint e testes em Linux e
Windows a cada envio.

### Roteiro de teste manual (cerca de 10 minutos)
1. **Câmera:** em *Câmera*, conecte a simulação e veja status, FPS e vídeo. Teste
   uma webcam (tipo USB, índice `0`) ou uma câmera RTSP. Desconecte o cabo ou o
   Wi-Fi e confira o aviso de perda de sinal e a reconexão.
2. **Quadra:** em *Quadra*, clique nos 4 cantos (ou em *Preencher (simulação)*),
   depois nos 2 pontos da rede. Confira se a grade sobreposta coincide com a
   areia. Ative *Modo teste* e clique em pontos dentro, fora e sobre a linha.
3. **Partida:** inicie uma partida, marque pontos com os botões ou com as setas
   `←`/`→`, corrija um ponto antigo (⇄), anule outro, desfaça com `Z`. Confira a
   troca de lado aos 7 pontos e o fim do set em 21 (com 2 de vantagem).
4. **Persistência:** com a partida em andamento, pare o servidor (Ctrl+C) e
   inicie de novo: a partida é retomada.
5. **Histórico:** veja a partida em *Histórico* e exporte o CSV.
6. **Análise (Fase 2):** em *Análise*, veja a bola marcada no vídeo (círculo verde,
   rastro amarelo, rastro magenta quando ela está escondida). Abra uma trajetória
   com *Ver* e baixe o CSV. Grave um clipe de 10 s e use *Analisar* nele.
7. **Contatos (Fase 3):** com a simulação e a quadra preenchida (*Quadra → Preencher
   (simulação)*), espere um rali completo (~40 s). Em *Análise → Contatos com a
   areia* devem aparecer 6 quiques: pontos na quadra, imagens e DENTRO/FORA/REVISAR no
   vídeo. Marque um veredito e confira a taxa de acerto. Na tela *Quadra*, veja a
   câmera estimada (altura de 4,5 m, a 10 m da lateral, na simulação).
8. **Arbitragem (Fase 4):** inicie uma partida e abra *Partida*. A cada fim de rali da
   simulação (~10 s) aparece uma sugestão em *Revisões pendentes*: confira a imagem e
   o motivo e confirme (botão ou **Enter**). Troque para *Automática* e veja os pontos
   claros entrarem sozinhos. Quando o saque visto não bate com o placar, o lance vai
   para revisão (`saque-x-placar`). Pause a partida e confira que nada é marcado.
9. **Validação (Fase 5):** em *Validação*, clique em *Gerar vídeo* (sem perturbação ou
   com uma) e abra *Anotar / relatório*. Navegue com ←/→, clique numa linha de evento
   para ir ao lance, marque um quique (Q + clique na bola) e apague (Del). Gere o
   relatório com a calibração `simulacao` e clique numa linha da tabela de ralis.
10. **Senha e replay (Fase 6):** em *Configurações → Acesso ao painel*, defina uma senha,
   clique em *Sair* e entre de novo (teste também uma senha errada). Na *Partida*, espere
   uma decisão e clique em *▶ Replay*: use ← → e C, mude a velocidade e baixe o vídeo.
   Remova a senha no fim, se quiser o painel aberto.
11. **Vídeo real:** siga o [guia de gravação](docs/GRAVACAO.md), envie o vídeo em
   *Validação*, calibre a quadra nele, anote e gere o relatório. Esse é o próximo passo
   que só pode ser feito em quadra.

## Limitações atuais
- **Sem HTTPS:** a senha passa pela rede local sem criptografia. Use em rede confiável ou
  atrás de uma VPN/túnel com HTTPS ([Tailscale](docs/TAILSCALE.md)).
- Por padrão o servidor atende só este computador (`127.0.0.1`). Com `--lan` (ou
  `--host 0.0.0.0`) ele fica aberto à rede; sem senha, avisa no terminal ao iniciar.
- O registro de contatos guarda os 500 mais recentes: revisões antigas de uma partida longa
  podem ficar sem imagem ("imagem indisponível"); o replay do lance continua disponível.
- O replay guarda só os últimos 8 s: decisões que chegam muito tarde (ou um pedido manual
  depois de mais de ~6 s) ficam com o trecho incompleto. A partida inteira pode ser
  gravada na página *Filmar*.
- **Nenhum vídeo de quadra real foi medido ainda.** As ferramentas da Fase 5 existem;
  os números deste documento são todos da simulação (com e sem perturbações).
- Teste de estresse (simulação): **nenhum ponto automático errado** em nenhuma perturbação
  isolada, mas: com todas as perturbações juntas o rastreamento cai a zero (o sistema
  fica sem decisões, não erra); câmera tremendo exige calibrar de novo (erro de até 1,3 m);
  luz variando e compressão forte geram objetos errados e quiques perdidos.
- **Saque por baixo** e **saque com efeito forte** não são reconhecidos: o rali fica sem
  decisão (use *Rali começou*). O efeito (giro) também tira a bola da física de queda
  livre e o quique pode ser descartado.
- **Bloqueio que só raspa** a bola: o sistema não vê o toque e sugere o ponto para o lado
  errado, mas com confiança de 40% (sempre revisão). O operador precisa corrigir.
- O tamanho aparente da bola **não serve** para medir profundidade (o detector erra o raio
  em até 50% com borrão e muito mais com compressão): fica só como evidência.
- A anotação é manual (cerca de 30 s a 1 min por rali). Acesso a quadro exato em MP4
  depende do codec; se a imagem não bater com o quadro, converta o vídeo para AVI/MJPG.
- **A arbitragem só foi medida na simulação** (5 ralis por ciclo de 63 s). Por isso o
  modo padrão é o *assistido*: o operador confirma cada ponto.
- Faltas que não são quique **não são detectadas**: toque na rede, 4 toques, condução,
  bola que bate na antena ou passa por fora dela, invasão, saque fora da ordem. O
  operador marca esses pontos manualmente (setas `←`/`→`), e isso encerra o rali.
- Se o quique que encerra o rali **não for detectado**, o rali termina sem decisão e o
  operador marca o ponto. Se depois a bola devolvida for confundida com um saque, um
  quique entre ralis pode virar sugestão. No modo assistido isso é descartado na revisão.
- O "último toque" é o início de cada trecho da trajetória. Toques muito leves (bloqueio
  que só raspa a bola) quase não quebram a trajetória e podem não ser vistos: a bola
  fora seria atribuída ao toque anterior.
- Saque reconhecido por regra simples (atrás da linha, alto, rápido). Saque por baixo,
  lento, não é reconhecido: use *Rali começou*.
- Com revisões pendentes, o placar (e o sacador esperado) fica para trás. Os saques
  seguintes podem ser marcados como `saque-x-placar` até o operador resolver a fila.
- **A detecção de contato só foi medida na simulação** (6 quiques por rali, câmera a
  4,5 m). Em quadra real espere quiques perdidos (bola escondida pelo jogador no
  momento do contato) e areia levantada confundindo o detector.
- Com **uma câmera só**, a profundidade (distância da câmera) é a medida mais fraca:
  um erro de 1 px vira vários centímetros na linha de fundo distante. Câmera alta
  (3 m ou mais) e perpendicular à lateral ajuda muito.
- Quando a bola some no instante do quique, o ponto é **extrapolado** pela queda: a
  confiança cai e o lance vai para revisão.
- Toque de jogador **colado na areia** (manchete com a bola a centímetros do chão) pode
  ser confundido com quique. Na simulação nenhum foi, mas ela não reproduz tudo.
- Efeito na bola (giro) não é modelado; vento forte também altera a trajetória.
- Os instantes das câmeras ao vivo são suavizados pelo ritmo de quadros; câmeras que
  descartam quadros sem avisar prejudicam o ajuste 3D.
- **O rastreamento só foi medido na simulação.** Em quadra real espere mais falhas:
  bola com a mesma cor da areia ou do céu, sombras, sol de frente, vento mexendo a
  rede e bandeiras, pessoas atrás da quadra e bolas de outras quadras.
- O detector clássico precisa de **câmera parada** (tripé) e de alguns segundos para
  aprender o fundo. Se a câmera se mover, clique em *Reiniciar análise*.
- Bola **parada** (no chão, na mão do sacador) não é detectada pelo método clássico.
  Quando a bola passa colada a um jogador, ela some por alguns quadros e a posição é prevista.
- O detector YOLO/ONNX está pronto para uso, mas **nenhum modelo treinado para vôlei
  de praia é fornecido**. O YOLO genérico (classe "sports ball") pode ser testado,
  mas costuma falhar com bola pequena e distante.
- Os clipes usam MJPG (~4 MB/s em 720p): servem para trechos, não para a partida inteira.
- A gravação da partida completa existe com o celular como câmera, sem som.
- A calibração usa um modelo de câmera sem distorção de lente. Lentes grande-angulares
  (olho de peixe) precisarão de correção de distorção. Sem ela, a câmera 3D pode não
  ser estimada (o sistema avisa e usa só a homografia, com menos precisão).
- Troca de lado no início do 2º/3º set e escolha de saque por set são ajustadas
  manualmente (botão *Trocar lados*).
- A visualização MJPEG é para acompanhamento. A análise das próximas fases usa os quadros originais.

## Documentação
- [Arquitetura e decisões técnicas](docs/ARQUITETURA.md)
- [Celular como câmera e senha por partida](docs/CELULAR.md)
- [Acesso remoto pelo Tailscale](docs/TAILSCALE.md)
- [Equipamentos para testes](docs/EQUIPAMENTOS.md)
- [Guia de gravação para validação](docs/GRAVACAO.md)
- [Roteiro de desenvolvimento por fases](docs/ROADMAP.md)
