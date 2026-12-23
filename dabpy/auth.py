"""
Keycloak authentication for the DAB O&M API.

Users registered in Keycloak call the O&M API with an access token sent in the
``Authorization: Bearer <token>`` header (no token in the URL path). Scripts get
the token with the OAuth2 *device login* flow:

1. a device login is started at the Keycloak realm (``/protocol/openid-connect/auth/device``);
2. the user opens the returned URL in a browser, logs in and approves;
3. the script polls ``/protocol/openid-connect/token`` until the tokens are issued.

Access tokens expire after a few minutes: they are refreshed automatically with
the ``refresh_token`` grant. Add the ``offline_access`` scope to get a refresh
token that survives the browser session (long running scripts).
"""

import json
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
KEYCLOAK_INFO_PATH = "/gs-service/services/support/auth/keycloak"


class AuthenticationError(RuntimeError):
    """Raised when a Keycloak access token cannot be obtained or refreshed."""


class KeycloakAuth:
    """
    Obtains and refreshes Keycloak access tokens for the DAB O&M API.

    Usually created through :meth:`KeycloakAuth.from_server`, which reads the
    Keycloak settings (realm issuer, scripts client id) published by DAB::

        auth = KeycloakAuth.from_server("https://www.hiscentral.isprambiente.gov.it")
        auth.login()                       # device login: open the printed URL
        client = HISCentralClient(auth=auth)

    Parameters
    ----------
    issuer : str
        Keycloak realm URL, e.g. ``https://auth.example.org/realms/users``.
    client_id : str
        Keycloak client used by scripts (``dab-cli`` by default).
    scope : str
        Requested scopes; ``"openid offline_access"`` gives a long lived refresh token.
    access_token, refresh_token : str, optional
        Existing tokens (e.g. saved from a previous session).
    token_file : str or Path, optional
        If given, tokens are loaded from and saved to this JSON file, so that the
        device login is not repeated while the refresh token is valid.
        The file contains credentials: keep it private.
    """

    def __init__(self, issuer, client_id="dab-cli", scope="openid",
                 access_token=None, refresh_token=None, token_file=None):
        if not issuer:
            raise ValueError("issuer is required")
        self.issuer = issuer.rstrip("/")
        self.client_id = client_id
        self.scope = scope
        self.access_token = access_token
        self.refresh_token = refresh_token
        self.expires_at = None          # unknown when tokens are given explicitly
        self.refresh_expires_at = None
        self.token_file = Path(token_file).expanduser() if token_file else None
        self.load_problem = None        # why the token file could not be used, if so
        if self.token_file and not access_token and not refresh_token:
            self._load_tokens()

    # ------------------------------------------------------------------ setup
    @classmethod
    def from_server(cls, server_url, scope="openid", token_file=None, **kwargs):
        """
        Create a KeycloakAuth from the Keycloak settings published by a DAB server.

        ``server_url`` is the DAB host (e.g. ``https://www.hiscentral.isprambiente.gov.it``);
        any path (such as a full O&M API base URL) is ignored.
        """
        parsed = urlparse(server_url)
        origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.netloc else server_url.rstrip("/")
        resp = requests.get(origin + KEYCLOAK_INFO_PATH, timeout=30)
        resp.raise_for_status()
        info = resp.json()
        if not info.get("enabled"):
            raise AuthenticationError(
                f"Keycloak accounts are not enabled on {origin}: use a personal token instead.")
        if not info.get("scriptsClientId"):
            raise AuthenticationError(
                f"Device login for scripts is not enabled on {origin}.")
        return cls(info["issuer"], client_id=info["scriptsClientId"], scope=scope,
                   token_file=token_file, **kwargs)

    @property
    def device_endpoint(self):
        return f"{self.issuer}/protocol/openid-connect/auth/device"

    @property
    def token_endpoint(self):
        return f"{self.issuer}/protocol/openid-connect/token"

    # ------------------------------------------------------------ device login
    def login(self, open_browser=False, timeout=None, verbose=True):
        """
        Run the device login: print the verification URL, then wait until the
        user approves it in the browser. Returns the access token.
        """
        resp = requests.post(self.device_endpoint,
                             data={"client_id": self.client_id, "scope": self.scope},
                             timeout=30)
        if resp.status_code != 200:
            raise AuthenticationError(f"Unable to start the device login: {_describe(resp)}")
        device = resp.json()

        url = device.get("verification_uri_complete") or device.get("verification_uri")
        if verbose:
            print("To authorize this script, open the following URL in a browser, log in and approve:")
            print(f"  {url}")
            if device.get("user_code"):
                print(f"  (code: {device['user_code']})")
        if open_browser:
            try:
                import webbrowser
                webbrowser.open(url)
            except Exception:
                pass

        interval = device.get("interval", 5)
        expires_in = timeout or device.get("expires_in", 600)
        deadline = time.time() + expires_in
        while time.time() < deadline:
            time.sleep(interval)
            resp = requests.post(self.token_endpoint, data={
                "grant_type": DEVICE_GRANT,
                "client_id": self.client_id,
                "device_code": device["device_code"],
            }, timeout=30)
            if resp.status_code == 200:
                self._store(resp.json())
                if verbose:
                    print("Login successful.")
                return self.access_token
            error = _error_code(resp)
            if error == "authorization_pending":
                continue
            if error == "slow_down":
                interval += 5
                continue
            raise AuthenticationError(f"Device login failed: {_describe(resp)}")
        raise AuthenticationError("Device login expired before it was approved.")

    # ---------------------------------------------------------------- refresh
    def refresh(self):
        """Get a new access token with the refresh_token grant."""
        if not self.refresh_token:
            raise AuthenticationError("No refresh token available: call login() first.")
        resp = requests.post(self.token_endpoint, data={
            "grant_type": "refresh_token",
            "client_id": self.client_id,
            "refresh_token": self.refresh_token,
        }, timeout=30)
        if resp.status_code != 200:
            raise AuthenticationError(f"unable to refresh the access token ({_describe(resp)})")
        self._store(resp.json())
        return self.access_token

    def get_access_token(self, margin=30):
        """
        Return a valid access token, refreshing it when it expires within
        ``margin`` seconds. Raises AuthenticationError if none is available.
        """
        if self.access_token and (self.expires_at is None or time.time() < self.expires_at - margin):
            return self.access_token
        if self.refresh_token:
            return self.refresh()
        if self.access_token:
            return self.access_token  # expired, but the server will tell
        raise AuthenticationError("Not logged in: call login() first.")

    def headers(self):
        """HTTP headers to authenticate a request."""
        return {"Authorization": f"Bearer {self.get_access_token()}"}

    @property
    def is_logged_in(self):
        return bool(self.access_token or self.refresh_token)

    @property
    def is_expired(self):
        """True when the access token is known to be expired."""
        return self.expires_at is not None and time.time() >= self.expires_at

    def logout(self):
        """Forget the tokens (and delete the token file, if any)."""
        self.access_token = self.refresh_token = None
        self.expires_at = self.refresh_expires_at = None
        if self.token_file and self.token_file.exists():
            self.token_file.unlink()

    # ---------------------------------------------------------------- storage
    def _store(self, tokens):
        now = time.time()
        self.access_token = tokens["access_token"]
        self.refresh_token = tokens.get("refresh_token", self.refresh_token)
        self.expires_at = now + tokens["expires_in"] if tokens.get("expires_in") else None
        # refresh_expires_in == 0 means no expiry (offline tokens)
        rexp = tokens.get("refresh_expires_in")
        self.refresh_expires_at = now + rexp if rexp else None
        self._save_tokens()

    def _save_tokens(self):
        if not self.token_file:
            return
        self.token_file.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "issuer": self.issuer,
            "client_id": self.client_id,
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": self.expires_at,
            "refresh_expires_at": self.refresh_expires_at,
        }
        self.token_file.touch(mode=0o600, exist_ok=True)
        self.token_file.write_text(json.dumps(data))

    def _load_tokens(self):
        if not self.token_file.exists():
            self.load_problem = "the token file does not exist"
            return
        try:
            data = json.loads(self.token_file.read_text())
        except (OSError, ValueError) as e:
            self.load_problem = f"the token file cannot be read ({e})"
            return
        if data.get("issuer") != self.issuer:
            self.load_problem = "the token file belongs to another server"
            return
        if data.get("refresh_expires_at") and time.time() > data["refresh_expires_at"]:
            self.load_problem = "the saved login has expired"
            return  # stale: a new login is needed
        self.access_token = data.get("access_token")
        self.refresh_token = data.get("refresh_token")
        self.expires_at = data.get("expires_at")
        self.refresh_expires_at = data.get("refresh_expires_at")

    def __repr__(self):
        state = "logged in" if self.is_logged_in else "not logged in"
        return f"<KeycloakAuth issuer={self.issuer} client_id={self.client_id} ({state})>"


def _error_code(resp):
    try:
        return resp.json().get("error")
    except ValueError:
        return None


def _describe(resp):
    try:
        body = resp.json()
        return f"HTTP {resp.status_code} {body.get('error', '')} {body.get('error_description', '')}".strip()
    except ValueError:
        return f"HTTP {resp.status_code}"
