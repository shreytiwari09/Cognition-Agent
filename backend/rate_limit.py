"""Keys for the slowapi rate limits."""
from fastapi import Request
from slowapi.util import get_remote_address


def client_ip(request: Request) -> str:
    """The visitor's address. Behind a proxy (Render) every request arrives from the proxy's address, which would make
    a limit global. The proxy appends the address it saw to X-Forwarded-For, so the LAST entry is the one a client
    cannot forge (earlier entries are whatever the client sent). Without the header, the socket address is used."""
    forwarded = ",".join(request.headers.getlist("x-forwarded-for")).split(",")[-1].strip()
    return forwarded or (request.client.host if request.client else get_remote_address(request))


def user_or_ip(request: Request) -> str:
    """The signed-in user when a dependency has put their uid on `request.state`, else the visitor's address."""
    uid = getattr(request.state, "uid", None)
    return f"user:{uid}" if uid else client_ip(request)
