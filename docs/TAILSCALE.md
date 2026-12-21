# Acesso pelo navegador com Tailscale

O servidor roda no computador ligado à câmera e o Tailscale publica o painel com HTTPS
só para os aparelhos da sua rede Tailscale (tailnet). São duas barreiras: estar na sua
tailnet e saber a senha do painel. Não é preciso abrir portas no roteador.

```
celular / notebook ──(Tailscale, HTTPS)──► computador da quadra ──► 127.0.0.1:8000
```

## Atalho no Windows

1. Dê dois cliques em `iniciar-windows.bat`: instala o que faltar, pede para criar a senha,
   inicia o servidor e abre o painel. Nas próximas vezes, só inicia.
2. Com ele aberto, dê dois cliques em `publicar-tailscale-windows.bat`: instala o Tailscale
   se faltar, pede o login e publica o painel.

Depois siga para o [passo 5](#5-acessar). Os passos 1 a 4 fazem o mesmo manualmente.

## 1. Instalar o projeto

No computador que vai ficar ligado, na pasta do projeto (Python 3.10+):

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
pip install -e .
```

## 2. Definir a senha (antes de publicar)

Sem senha, o painel fica aberto a todos que alcançarem o endereço.

```bash
python -m beach_referee --set-password
```

## 3. Iniciar o servidor

```bash
python -m beach_referee --port 8000
```

**Não use `--lan`**: o Tailscale conversa com o servidor dentro do próprio computador, e
assim ele não fica exposto ao Wi-Fi.

## 4. Publicar no Tailscale

Instale o Tailscale (https://tailscale.com/download) neste computador e entre na sua
conta. Em outro terminal:

```bash
tailscale serve --bg 8000
```

Na primeira vez ele pode mostrar um link para ativar o HTTPS na sua tailnet: abra, aceite
e repita o comando. No Linux pode ser preciso usar `sudo`. O endereço aparece na saída, no
formato `https://NOME-DO-PC.SUA-TAILNET.ts.net`, e também em:

```bash
tailscale serve status
```

O nome do computador e da tailnet entram no registro público de certificados. Se o nome do
computador revelar algo, troque-o no painel do Tailscale antes de ativar o HTTPS.

## 5. Acessar

Instale o Tailscale no celular ou notebook, entre na mesma conta, abra o endereço
`https://...ts.net` e digite a senha. A sessão dura 30 dias.

Para outra pessoa: compartilhe o computador com ela (*Share* no painel do Tailscale) e passe
a senha. Ela é só de quem administra; as outras pessoas criam a própria conta na tela de entrada.

## Manter no ar

- O `serve --bg` volta sozinho quando o computador reinicia. O **servidor do projeto não**:
  é preciso repetir o passo 3 (ou criar uma tarefa de inicialização no sistema).
- Desative a suspensão do computador.
- Para tirar do ar: `tailscale serve reset` (remove tudo o que este computador publica com
  o Serve).

## Abrir para qualquer celular (Funnel)

Com o Funnel, o mesmo endereço abre em qualquer aparelho, **sem instalar o Tailscale**. Só o
computador do servidor continua com ele. Em troca, a tela de login fica visível para a internet
inteira e o vídeo passa pelos servidores do Tailscale, que limitam a banda.

1. Atualize o projeto e troque a senha do painel por uma de **12 caracteres ou mais** (no
   computador, em *Configurações*). Pela internet, uma senha menor não entra.
2. Publique:

```bash
tailscale funnel --bg 8000
```

Para voltar a ser só da sua rede Tailscale:

```bash
tailscale funnel --https=443 off
tailscale serve --bg 8000
```

O que protege o painel aberto: sem senha definida, nada responde pela internet; 5 erros em
1 minuto bloqueiam o endereço por 60 s; muitos erros somados travam novas entradas por alguns
instantes; quem entra pelo ID só alcança a partida em andamento, e cada
conta só as próprias partidas. O cadastro é livre; feche-o em *Configurações → Contas*. Deixe ligado só quando precisar.

## Problemas comuns

| Sintoma | O que verificar |
|---|---|
| Erro 502 | O servidor do projeto está rodando na porta 8000? |
| Endereço não abre | O Tailscale está conectado nos dois aparelhos? |
| Certificado demora na primeira vez | Normal: espere alguns segundos e recarregue. |
| Vídeo lento | `tailscale status` mostra `relay`? A conexão não é direta; reduza o FPS e a qualidade do vídeo. |
| Esqueci a senha | Pare o servidor, `python -m beach_referee --set-password` e inicie de novo. |
