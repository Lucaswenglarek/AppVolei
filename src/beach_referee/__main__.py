"""Ponto de entrada: `python -m beach_referee` ou `beach-referee`."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Beach Referee AI - servidor local")
    parser.add_argument("--host", default="127.0.0.1",
                        help="Endereço de escuta. Padrão 127.0.0.1: só este computador acessa. "
                             "Use --host 0.0.0.0 (ou --lan) para abrir a outros aparelhos da rede.")
    parser.add_argument("--lan", action="store_true", help="Atalho para --host 0.0.0.0 (acessível na rede local)")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--data", default="data", help="Pasta de dados locais (quadras, partidas, configurações)")
    parser.add_argument("--log-level", default="info")
    parser.add_argument("--set-password", action="store_true", help="Define a senha do painel e sai")
    parser.add_argument("--clear-password", action="store_true", help="Remove a senha do painel (painel aberto) e sai")
    args = parser.parse_args()
    if args.lan:
        args.host = "0.0.0.0"

    if args.set_password or args.clear_password:
        from beach_referee.api.auth import AuthError, AuthManager

        auth = AuthManager(Path(args.data))
        if args.clear_password:
            auth.clear()
            print("Senha removida: o painel está aberto para quem acessar o endereço.")
            return
        import getpass

        pw = getpass.getpass("Nova senha do painel: ")
        if pw != getpass.getpass("Repita a senha: "):
            raise SystemExit("As senhas não conferem.")
        try:
            auth.set_password(pw)
        except AuthError as e:
            raise SystemExit(str(e)) from e
        print("Senha definida. Sessões abertas foram encerradas.")
        return

    logging.basicConfig(
        level=args.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    import uvicorn

    from beach_referee.api.app import create_app

    app = create_app(Path(args.data))
    app.state.core.listen_host = args.host
    if args.host not in ("127.0.0.1", "localhost", "::1") and not app.state.core.auth.enabled:
        logging.getLogger("beach_referee").warning(
            "Painel SEM senha e aberto na rede (%s). Defina uma em Configurações → Acesso "
            "ou com: python -m beach_referee --set-password", args.host)
    shown = "localhost" if args.host in ("127.0.0.1", "::1", "0.0.0.0") else args.host
    print(f"\n  Beach Referee AI: abra http://{shown}:{args.port} no navegador"
          + ("  (aberto à rede local)" if args.host == "0.0.0.0" else "  (só este computador)") + "\n")
    uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level)


if __name__ == "__main__":
    main()
