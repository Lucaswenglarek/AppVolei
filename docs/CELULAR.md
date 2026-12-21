# Celular como câmera e senha por partida

O celular filma pelo navegador; o computador recebe a imagem, analisa, marca as sugestões e
grava. O painel precisa ser aberto pelo endereço `https://...ts.net` do
[Tailscale](TAILSCALE.md): sem HTTPS o navegador não libera a câmera.

## Filmar
1. No painel, abra **Filmar** e toque em **Começar a filmar**. Permita o uso da câmera.
2. Celular deitado, em tripé firme, ligado na energia, com a página aberta e a tela ligada.
3. Em outro aparelho, abra **Quadra** e marque os 4 cantos na imagem.

Com *Gravar a partida no computador* marcado, a partida vai para `data/videos` em arquivos de
até 10 minutos e aparece em **Minhas partidas** só para quem criou a partida. A gravação usa a imagem recebida, então depende da
rede: 720p usa em torno de 20 Mbps. Não há som. Para a melhor qualidade possível, grave com o
aplicativo de câmera do celular e envie o vídeo em **Validação** depois.

## Entrar na partida
1. **Quem organiza** entra com a própria conta (ou a senha do painel), cria a partida e define a senha dela (exige que
   o painel tenha senha). Aparecem o **ID da partida** e o botão **Convidar**, que envia um link
   com o ID já preenchido. A senha não vai no link.
2. **Os outros celulares** abrem o endereço, tocam em **Entrar em uma partida** e digitam o ID e a
   senha da partida.
3. Cada um escolhe: **Filmar**, **Assistir** (vídeo, placar e replays) ou **Marcar pontos**.

Quem entra pelo ID não acessa configurações, histórico, vídeos nem outras partidas, e perde o
acesso quando outra partida começa ou a senha muda. As três opções usam a mesma senha: quem
assiste também pode abrir o placar e marcar pontos. O aparelho precisa alcançar o endereço:
pelo Tailscale (mesma conta ou computador compartilhado) ou com o
[Funnel](TAILSCALE.md#abrir-para-qualquer-celular-funnel) ligado.

Só há uma partida em andamento e um celular filmando por vez: se outro começar, ele assume.
