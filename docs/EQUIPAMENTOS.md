# Equipamentos para testes

Nenhum equipamento é necessário para desenvolver as Fases 1 e 2: a simulação e
vídeos gravados bastam. Para a validação real (Fase 5):

## Mínimo (protótipo de baixo custo)

| Item | Especificação | Observação |
|---|---|---|
| Câmera | Webcam USB **1080p a 60 fps** (com saída MJPG) **ou** câmera IP/segurança com RTSP 1080p a 30 fps ou mais | Prefira lente sem grande-angular exagerado (campo de visão de até ~90°) |
| Computador | Notebook ou mini PC com CPU Intel i5/Ryzen 5 (8ª geração ou mais nova), 8 GB de RAM | Suficiente para a Fase 1 e para um detector leve em CPU |
| Suporte | Tripé firme de 2,5 a 3,5 m (ou poste/alambrado), na lateral, alinhado com a rede, de 3 a 6 m da linha lateral | A câmera **não pode se mexer** depois da calibração. Use contrapeso contra vento |
| Rede | Roteador Wi-Fi local (não precisa de internet) | Para tablet ou celular como painel |
| Energia | Tomada ou power bank/estação de energia para partidas completas | |
| Cabo | USB ativo (com repetidor) se passar de 3 m. Para RTSP, cabo de rede ou PoE | Wi-Fi para a câmera aumenta a latência e as falhas |

## Recomendado (Fases 3 a 5, detecção em tempo real a 60 fps)

| Item | Especificação |
|---|---|
| Processamento | Mini PC com GPU NVIDIA (ex.: RTX 3050 ou superior) **ou** NVIDIA Jetson Orin Nano/NX (Opção B parcial) |
| Câmera | Câmera de máquina/visão industrial ou de ação com 1080p a 60 fps, obturador rápido (1/1000 s ou menor) para reduzir o rastro da bola, e exposição manual |
| Segunda câmera (opcional) | No lado oposto ou na diagonal, para reduzir oclusões e melhorar as linhas de fundo |

## Para criar o conjunto de dados (treino do modelo)
- Gravar partidas reais em 1080p a 60 fps, com sol, sombra e fim de tarde, em várias quadras.
- Anotar a bola e os instantes de contato. Ferramentas gratuitas: CVAT ou Label Studio.
- Treino gratuito em GPU: Google Colab ou Kaggle Notebooks.

## Celular (opcional)
O celular pode ser usado **como câmera** (apps de câmera IP, como "IP Webcam" no
Android, ou apps RTSP no iPhone), mas superaquecimento, bateria e
estabilização automática prejudicam o uso. Ele é mais indicado **como painel**:
basta abrir `http://IP-DO-COMPUTADOR:8000` no navegador.
