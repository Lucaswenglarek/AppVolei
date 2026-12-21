# Guia de gravação para validação (Fase 5)

Objetivo: gravar vídeos de quadra real que sirvam para **medir** o sistema. Um vídeo
bom para validação é parecido com o que a câmera do sistema verá na partida: câmera
parada, na lateral, mostrando a quadra inteira.

Não é preciso gravar uma partida oficial. Um treino com saques e ralis curtos já serve.
O que importa é ter **muitos quiques e fins de rali**, perto e longe da câmera, com bola
dentro e fora.

## 1. Posição da câmera

| Item | Recomendado | Mínimo aceitável |
|---|---|---|
| Lado | Lateral da quadra, alinhada com a rede | Lateral, até ~3 m deslocada da rede |
| Distância da linha lateral | 5 a 10 m | o suficiente para os 4 cantos caberem na imagem |
| Altura | **3 a 5 m** (escada, arquibancada, poste, alambrado) | 2 m (a profundidade piora muito abaixo disso) |
| Enquadramento | Os 4 cantos da quadra + ~1 m de areia além das linhas de fundo | 4 cantos visíveis |
| Inclinação | Horizonte reto, câmera olhando para o centro da quadra | |

Por que alto: com uma câmera só, a distância até a câmera (profundidade) é a medida mais
fraca. De cima, a linha de fundo distante fica maior na imagem e 1 pixel de erro vale menos.

## 2. Configurações

| Item | Recomendado | Evite |
|---|---|---|
| Resolução | 1920×1080 | abaixo de 1280×720 |
| Quadros por segundo | **60 fps** | 24/25 fps (o quique "pula" entre quadros) |
| Obturador / exposição | Manual, rápido (1/1000 s ou menos) se a câmera deixar | automático com rastro longo da bola |
| Foco | Fixo, na quadra | foco automático "caçando" |
| Estabilização | **Desligada** (com tripé) | estabilização digital (move a imagem e estraga a calibração) |
| Zoom | Fixo durante todo o vídeo | mexer no zoom (exige calibrar de novo) |
| Formato | MP4 (H.264) ou AVI | formatos raros que o OpenCV não lê |
| Lente | Normal (até ~90° de campo de visão) | olho de peixe, "super wide" |

Uma câmera de ação ou uma câmera IP servem. O celular serve **só para gravar estes vídeos
de teste** (não é a câmera do sistema): use tripé, modo manual, 60 fps e estabilização desligada.

## 3. Condições para variar (um vídeo por condição é o ideal)
- Sol alto, sol baixo de frente para a câmera (contraluz), nublado, fim de tarde.
- Vento (rede e bandeiras mexendo; tripé tremendo).
- Público ou pessoas andando atrás da quadra; outras quadras com bola ao fundo.
- Bolas de cores diferentes (a amarela/azul oficial e uma de cor parecida com a areia).

## 4. Durante a gravação
1. **Comece a gravar com a quadra vazia por 5 s** (o detector aprende o fundo).
2. Não mexa na câmera até o fim. Se mexer, pare e comece outro vídeo.
3. De preferência, filme as linhas da quadra bem esticadas e visíveis (calibração).
4. Grave de 5 a 20 minutos por vídeo. Arquivos muito longos demoram para anotar.
5. Se possível, tenha alguém anotando no papel os lances duvidosos (bola na linha).

## 5. Depois de gravar
1. **Calibre a quadra no próprio vídeo**: em *Câmera*, escolha o tipo *Arquivo* com o
   vídeo; em *Quadra*, marque os 4 cantos e a rede e salve com um nome (ex.:
   `quadra-clube-camera-alta`). A calibração tem que ser da mesma câmera e enquadramento.
2. Em *Validação*, envie o vídeo (ou copie para a pasta `data/videos`).
3. Abra *Anotar / relatório* e marque, quadro a quadro:
   - **Quique (Q)**: primeiro quadro com a bola na areia, clique no centro da bola;
   - **Saque (S)** e **Toque (T)**: quadro do contato, clique na bola;
   - **Fim de rali (F)**: quem pontuou e o motivo (dentro, fora, falta).
   Dica: use *Tocar* e pare (Espaço) perto de cada lance; depois ajuste com ←/→.
   Um rali leva de 30 s a 1 min para anotar.
4. Escolha a calibração e clique em **Gerar relatório**.
5. O número mais importante é **Pontos automáticos ERRADOS**, que precisa ser zero.
   Depois vêm os ralis decididos certo e os quiques achados.

Pela linha de comando (mesmo resultado):

```bash
python -m beach_referee.tools.validate data/videos/treino.mp4 \
    --annotations data/annotations/videos__treino.json \
    --court data/courts/quadra-clube-camera-alta.json --out relatorio.md
```

## 6. Quanto gravar antes de confiar
Um vídeo não prova nada. Como referência inicial: **pelo menos 200 fins de rali**, em
**pelo menos 3 condições de luz** e **2 quadras**, com zero pontos automáticos errados e
mais de 95% dos ralis decididos certo, antes de considerar o modo automático numa
partida de verdade. Mesmo assim, mantenha o operador e o modo assistido no começo.
