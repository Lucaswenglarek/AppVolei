# Celular como câmera e senha por partida

O celular filma pelo navegador; o computador recebe a imagem, analisa, marca as sugestões e
grava. O painel precisa ser aberto pelo endereço `https://...ts.net` do
[Tailscale](TAILSCALE.md): sem HTTPS o navegador não libera a câmera.

## Filmar
1. No painel, abra **Celular** e toque em **Começar a filmar**. Permita o uso da câmera.
2. Celular deitado, em tripé firme, ligado na energia, com a página aberta e a tela ligada.
3. Em outro aparelho, abra **Quadra** e marque os 4 cantos na imagem.

Com *Gravar a partida no computador* marcado, a partida vai para `data/videos` em arquivos de
até 10 minutos e aparece em **Validação**. A gravação usa a imagem recebida, então depende da
rede: 720p usa em torno de 20 Mbps. Não há som. Para a melhor qualidade possível, grave com o
aplicativo de câmera do celular e envie o vídeo em **Validação** depois.

## Senha da partida
Em **Partida → Acesso a esta partida**, crie uma senha (exige que o painel já tenha senha). Quem
entra com ela, na mesma tela de login, escolhe **Filmar** ou **Acompanhar** (placar, vídeo,
replays, revisões e pontos). Não acessa configurações, histórico, vídeos nem outras partidas, e
perde o acesso quando outra partida começa ou a senha muda. O aparelho também precisa alcançar o
endereço pelo Tailscale (mesma conta ou computador compartilhado).

Só há uma partida em andamento e um celular filmando por vez: se outro começar, ele assume.
