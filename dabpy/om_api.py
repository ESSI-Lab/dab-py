import requests
import pandas as pd
import urllib.parse
import matplotlib.pyplot as plt
from datetime import datetime
from pathlib import Path
import time

from .auth import KeycloakAuth, AuthenticationError

pd.set_option("display.max_columns", None)
pd.set_option("display.max_colwidth", None)
pd.set_option("display.expand_frame_repr", False)

# --- Feature and Observation classes ---
class Feature:
    def __init__(self, feature_json):
        self.id = feature_json["id"]
        self.name = feature_json.get("name", "")
        self.coordinates = feature_json.get("shape", {}).get("coordinates", [])
        self.parameters = {param["name"]: param["value"] for param in feature_json.get("parameter", [])}
        self.related_party = feature_json.get("relatedParty", [])
        self.contact_name = self.related_party[0].get("individualName", "") if self.related_party else ""
        self.contact_email = self.related_party[0].get("electronicMailAddress", "") if self.related_party else ""

    def to_dict(self):
        return {
            "ID": self.id,
            "Name": self.name,
            "Coordinates": ", ".join(str(c) for c in self.coordinates[:2]),
            "Source": self.parameters.get("source", ""),
            "Identifier": self.parameters.get("identifier", ""),
            "Contact Name": self.contact_name,
            "Contact Email": self.contact_email
        }

    def __repr__(self):
        return f"<Feature id={self.id} name={self.name}>"

class Observation:
    def __init__(self, obs_json):
        params = {param["name"]: param["value"] for param in obs_json.get("parameter", [])}
        self.id = obs_json["id"]
        self.source = params.get("source")
        self.observed_property = obs_json.get("observedProperty", {}).get("title")
        self.phenomenon_time_begin = obs_json.get("phenomenonTime", {}).get("begin")
        self.phenomenon_time_end = obs_json.get("phenomenonTime", {}).get("end")
        self.feature_of_interest = obs_json.get("featureOfInterest", {}).get("href")
        result = obs_json.get("result", {})
        self.uom = result.get("defaultPointMetadata", {}).get("uom", "")
        self.points = result.get("points", [])

    def to_dict(self):
        return {
            "ID": self.id,
            "Source": self.source,
            "Observed Property": self.observed_property,
            "Phenomenon Time Begin": self.phenomenon_time_begin,
            "Phenomenon Time End": self.phenomenon_time_end
        }

    def __repr__(self):
        return f"<Observation id={self.id} property={self.observed_property}>"

class Download:
    """Represents a single download record."""
    def __init__(self, download_json, client=None):
        self.client = client
        self.downloadName = download_json.get("downloadName")
        self.sizeInMB = download_json.get("sizeInMB")
        self.status = download_json.get("status")
        self.timestamp = download_json.get("timestamp")
        self.locator = download_json.get("locator")
        self.id = download_json.get("id")

    def to_dict(self):
        return {
            "File Name": self.downloadName,
            "ID": self.id,
            "Status": self.status,
            "Download Link": self.locator,
            "Size (in MB)": self.sizeInMB,
            "Timestamp": self.timestamp
        }

    def delete(self):
        if not self.client:
            raise RuntimeError("Download is not attached to a client.")
        return self.client.delete_download(self.id)

    def __repr__(self):
        return f"<Download id={self.id} name={self.downloadName} status={self.status}>"

class DeleteResult:
    def __init__(self, download_id: str, status: str = "deleted"):
        self.status = status
        self.id = download_id

    def to_dict(self):
        return {
            "status": self.status,
            "id": self.id
        }

    def __repr__(self):
        return f"ID = {self.id} | status = {self.status}"

# --- Collections with per-page support ---
class FeaturesCollection:
    """Collection of features with per-page pagination."""
    def __init__(self, client, constraints, initial_features=None, resumption_token=None, page=1, verbose=True):
        self.client = client
        self.constraints = constraints
        self.features = initial_features or []
        self.current_page_features = initial_features or []
        self.resumption_token = resumption_token
        self.completed = False
        self.page = page
        self.verbose = verbose
        if self.verbose:
            self._print_summary(len(self.current_page_features))

    def __len__(self):
        return len(self.features)

    def __getitem__(self, idx):
        return self.features[idx]

    def next(self):
        if self.completed or not self.resumption_token:
            print("No more data to fetch.")
            return self

        url = self.client._url("features", self.constraints.to_query(exclude=("includeData", "useCache", "format")),
                               f"resumptionToken={urllib.parse.quote(self.resumption_token)}")
        self.page += 1
        if self.verbose:
            print(f"Retrieving page {self.page}: {self.client._obfuscate_token(url)}")
        data = self.client._get_json(url)

        new_features = [Feature(f) for f in data.get("results", [])]
        self.current_page_features = new_features
        self.features.extend(new_features)
        token = data.get("resumptionToken")
        self.resumption_token = token.split(",")[0] if token else None
        self.completed = data.get("completed", True) or not self.resumption_token

        if self.verbose:
            self._print_summary(len(new_features))

        return self

    def to_df(self):
        return pd.DataFrame([f.to_dict() for f in self.current_page_features])

    def _print_summary(self, n_returned):
        prefix = "first" if self.page == 1 else "next"
        msg = f"Returned {prefix} {n_returned} features"
        if self.completed:
            print(msg + " (completed, data finished).")
        elif self.resumption_token:
            print(msg + " (not completed, more data available).\nUse .next() to move to the next page.")
        else:
            print(msg + " (completed, data finished).")  # edge case: no token but completed=False

class ObservationsCollection:
    """Collection of observations with per-page pagination."""
    def __init__(self, client, constraints, initial_obs=None, resumption_token=None, page=1, verbose=True):
        self.client = client
        self.constraints = constraints
        self.observations = initial_obs or []
        self.current_page_obs = initial_obs or []
        self.resumption_token = resumption_token
        self.completed = False
        self.page = page
        self.verbose = verbose
        if self.verbose:
            self._print_summary(len(self.current_page_obs))

    def __len__(self):
        return len(self.observations)

    def __getitem__(self, idx):
        return self.observations[idx]

    def next(self):
        if self.completed or not self.resumption_token:
            print("No more data to fetch.")
            return self

        url = self.client._url("observations", self.constraints.to_query(),
                               f"resumptionToken={urllib.parse.quote(self.resumption_token)}")
        self.page += 1
        if self.verbose:
            print(f"Retrieving page {self.page}: {self.client._obfuscate_token(url)}")
        data = self.client._get_json(url)

        new_obs = [Observation(o) for o in data.get("member", [])]
        self.current_page_obs = new_obs
        self.observations.extend(new_obs)
        token = data.get("resumptionToken")
        self.resumption_token = token.split(",")[0] if token else None
        self.completed = data.get("completed", True) or not self.resumption_token

        if self.verbose:
            self._print_summary(len(new_obs))

        return self

    def to_df(self):
        return pd.DataFrame([o.to_dict() for o in self.current_page_obs])

    def _print_summary(self, n_returned):
        prefix = "first" if self.page == 1 else "next"
        msg = f"Returned {prefix} {n_returned} observations"
        if self.completed:
            print(msg + " (completed, data finished).")
        elif self.resumption_token:
            print(msg + " (not completed, more data available).\nUse .next() to move to the next page.")
        else:
            print(msg + " (completed, data finished).")  # edge case


class DownloadsCollection:
    """Collection of Download objects with simple list behavior."""

    def __init__(self, downloads_list=None):
        self.downloads = downloads_list or []

    def __len__(self):
        return len(self.downloads)

    def __getitem__(self, idx):
        return self.downloads[idx]

    def to_df(self):
        return pd.DataFrame([d.to_dict() for d in self.downloads])

    def __repr__(self):
        return f"<DownloadsCollection count={len(self.downloads)}>"

class PropertiesResult:
    """
    Result of a properties request: the available property names (no property
    given) or the values of a property with their occurrences.
    The raw JSON response is in ``data``.
    """
    def __init__(self, client, prop, constraints, data, page=1, verbose=True):
        self.client = client
        self.property = prop
        self.constraints = constraints
        self.page = page
        self.verbose = verbose
        self.values = []
        self.resumption_token = None
        self.completed = True
        self._add(data)

    def _add(self, data):
        self.data = data
        self.current_page_values = _first_list(data)
        self.values.extend(self.current_page_values)
        token = data.get("resumptionToken") if isinstance(data, dict) else None
        self.resumption_token = token.split(",")[0] if token else None
        self.completed = (data.get("completed", True) if isinstance(data, dict) else True) \
            or not self.resumption_token
        if self.verbose:
            msg = f"Returned {len(self.current_page_values)} values"
            if not self.completed:
                msg += " (not completed, more data available).\nUse .next() to move to the next page."
            print(msg)

    def next(self):
        if self.completed:
            print("No more data to fetch.")
            return self
        self.page += 1
        data = self.client._properties_request(self.property, self.constraints,
                                               self.resumption_token, self.verbose, self.page)
        self._add(data)
        return self

    def __len__(self):
        return len(self.values)

    def __getitem__(self, idx):
        return self.values[idx]

    def __iter__(self):
        return iter(self.values)

    def to_df(self):
        """DataFrame of the values of the current page."""
        rows = [v if isinstance(v, dict) else {"value": v} for v in self.current_page_values]
        return pd.DataFrame(rows)

    def __repr__(self):
        return f"<PropertiesResult property={self.property} count={len(self.values)}>"


def _first_list(data):
    """The first list found in a JSON response (e.g. {"countries": [...]})."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key, value in data.items():
            if isinstance(value, list) and key != "resumptionToken":
                return value
    return []


# --- Main DAB Client Class ---
PREPRODUCTION_SERVER = "https://gs-service-preproduction.geodab.eu"
WHOS_SERVER = "https://whos.geodab.eu"
HIS_CENTRAL_SERVER = "https://www.hiscentral.isprambiente.gov.it"

TOKEN_PATH = "/gs-service/services/essi/token/{token}/view/{view}/om-api/"
BEARER_PATH = "/gs-service/services/essi/view/{view}/om-api/"


class DABClient:
    """
    Generic DAB client for the O&M API (properties, features, observations, downloads).

    Two ways to authenticate:

    * **personal token** (users registered before Keycloak): ``DABClient(token="...", view="...")``;
      the token is sent in the URL path.
    * **Keycloak account**: the access token is sent in the ``Authorization: Bearer`` header::

          client = DABClient(view="his-central", server_url="https://www.hiscentral.isprambiente.gov.it")
          client.login()        # device login: open the printed URL and approve

      or pass an existing ``auth=KeycloakAuth(...)`` or a raw ``access_token="..."``.

    Parameters
    ----------
    token : str, optional
        Personal token.
    view : str
        DAB view (e.g. ``whos``, ``his-central``).
    base_url_template : str, optional
        Legacy: full O&M API URL template with ``{token}`` and ``{view}`` placeholders.
    server_url : str, optional
        DAB server, e.g. ``https://whos.geodab.eu`` (default: the preproduction server).
    auth : KeycloakAuth, optional
        Keycloak authentication, used when no personal token is given.
    access_token : str, optional
        A Keycloak access token to use as is (it will not be refreshed).
    token_file : str or Path, optional
        Where :meth:`login` keeps the Keycloak tokens between sessions
        (e.g. ``~/.dabpy/tokens.json``). The file contains credentials.
    """
    def __init__(self, token=None, view="{view}", base_url_template=None,
                 server_url=None, auth=None, access_token=None, token_file=None):
        if token == "{token}":
            token = None  # legacy placeholder default
        self.token = token
        self.view = view
        self.auth = auth
        self.token_file = token_file
        if access_token and not auth:
            self.auth = _StaticToken(access_token)

        if base_url_template:
            parsed = urllib.parse.urlparse(base_url_template)
            self.server_url = server_url or f"{parsed.scheme}://{parsed.netloc}"
            self.base_url_template = base_url_template
        else:
            self.server_url = (server_url or PREPRODUCTION_SERVER).rstrip("/")
            self.base_url_template = self.server_url + TOKEN_PATH

        self.base_url = self._build_base_url()

    @property
    def uses_bearer_token(self):
        """True when requests are authenticated with a Keycloak access token."""
        return not self.token

    def _build_base_url(self):
        if self.token:
            return self.base_url_template.format(token=self.token, view=self.view)
        return self.server_url + BEARER_PATH.format(view=self.view)

    # --- Authentication ---
    def login(self, scope="openid", open_browser=False, token_file=None, verbose=True,
              interactive=True):
        """
        Log in with a Keycloak account (device login): open the printed URL in a
        browser, log in and approve. Use ``scope="openid offline_access"`` for
        long running scripts. Tokens are refreshed automatically afterwards.

        With ``interactive=False`` (scheduled jobs) only the saved tokens are used:
        if they are missing or no longer valid, AuthenticationError is raised at once
        instead of starting a device login that nobody would approve.
        """
        if self.token:
            raise RuntimeError("This client uses a personal token: login() is not needed.")
        token_file = token_file or self.token_file
        if not isinstance(self.auth, KeycloakAuth):
            self.auth = KeycloakAuth.from_server(self.server_url, scope=scope, token_file=token_file)
        reason = self.auth.load_problem or "no saved login"
        if self.auth.is_logged_in:
            try:
                self.auth.get_access_token()
                if self.auth.is_expired:
                    raise AuthenticationError("the saved access token has expired")
                if verbose:
                    print("Already logged in (saved tokens).")
                return self.auth
            except AuthenticationError as e:
                reason = str(e)
        if not interactive:
            where = f" (token file: {self.auth.token_file})" if self.auth.token_file else ""
            raise AuthenticationError(
                f"Login required: {reason}{where}. Log in interactively once to renew the saved login.")
        self.auth.login(open_browser=open_browser, verbose=verbose)
        self.base_url = self._build_base_url()
        return self.auth

    def logout(self):
        if self.auth:
            if isinstance(self.auth, KeycloakAuth):
                self.auth.logout()
            self.auth = None

    def _headers(self):
        if self.token:
            return {}
        if not self.auth:
            raise AuthenticationError(
                "No credentials: pass a personal token, or call client.login() "
                "to log in with a Keycloak account.")
        return self.auth.headers()

    def _request(self, method, url, **kwargs):
        """Send an authenticated request; refresh the access token once on HTTP 401."""
        resp = requests.request(method, url, headers=self._headers(), **kwargs)
        if resp.status_code == 401 and isinstance(self.auth, KeycloakAuth) and self.auth.refresh_token:
            try:
                self.auth.refresh()
            except AuthenticationError as e:
                raise AuthenticationError(f"Access token refused and {e}: call client.login() again.") from e
            resp = requests.request(method, url, headers=self._headers(), **kwargs)
        if resp.status_code == 401:
            reason = resp.headers.get("WWW-Authenticate", "")
            raise AuthenticationError(
                f"Access token refused (HTTP 401) {reason}".strip() + ": call client.login() again.")
        if resp.status_code == 403:
            raise AuthenticationError(
                f"Access denied (HTTP 403) to {self._obfuscate_token(url)}: check your token and view.")
        resp.raise_for_status()
        return resp

    def _get_json(self, url):
        return self._request("GET", url).json()

    def _url(self, operation, *query_parts):
        query = "&".join(q for q in query_parts if q)
        return f"{self.base_url}{operation}" + (f"?{query}" if query else "")

    def _obfuscate_download_id_in_url(self, url: str) -> str:
        """
        Obfuscate email part of download_id inside query string.
        Example:
        id=email@domain:uuid → id=***:uuid
        """
        if "id=" not in url:
            return url

        prefix, id_part = url.split("id=", 1)

        # Handle URL-encoded colon
        if "%3A" in id_part:
            _, uuid_part = id_part.split("%3A", 1)
            return f"{prefix}id=***%3A{uuid_part}"

        # Handle plain colon
        if ":" in id_part:
            _, uuid_part = id_part.split(":", 1)
            return f"{prefix}id=***:{uuid_part}"

        return url

    def _obfuscate_token(self, url: str) -> str:
        """Obfuscate token and download ID for safe printing."""
        if self.token:
            url = url.replace(self.token, "***")
        url = self._obfuscate_download_id_in_url(url)
        return url

    def get_features(self, constraints, verbose=True):
        url = self._url("features", constraints.to_query(exclude=("includeData", "useCache", "format")))
        if verbose:
            print(f"Retrieving page 1: {self._obfuscate_token(url)}")
        data = self._get_json(url)

        features_list = [Feature(f) for f in data.get("results", [])]
        token = data.get("resumptionToken")
        resumption_token = token.split(",")[0] if token else None
        collection = FeaturesCollection(self, constraints, features_list, resumption_token, page=1, verbose=verbose)
        collection.completed = data.get("completed", True)
        return collection

    def get_observations(self, constraints, verbose=True):
        url = self._url("observations", constraints.to_query())
        if verbose:
            print(f"Retrieving page 1: {self._obfuscate_token(url)}")
        data = self._get_json(url)

        obs_list = [Observation(o) for o in data.get("member", [])]
        token = data.get("resumptionToken")
        resumption_token = token.split(",")[0] if token else None
        collection = ObservationsCollection(self, constraints, obs_list, resumption_token, page=1, verbose=verbose)
        collection.completed = data.get("completed", True)
        return collection

    def get_observation_with_data(self, observation_id, begin=None, end=None, useCache=None):
        url = self.base_url + f"observations?includeData=true&observationIdentifier={urllib.parse.quote(observation_id, safe='')}"
        if begin:
            url += "&beginPosition=" + urllib.parse.quote(begin, safe='')
        if end:
            url += "&endPosition=" + urllib.parse.quote(end, safe='')
        if useCache is not None:
            url += f"&useCache={str(bool(useCache)).lower()}"
        print("Retrieving " + self._obfuscate_token(url))
        data = self._get_json(url)
        if "member" not in data or not data["member"]:
            print("No observation data available for the requested time range.")
            return None
        return Observation(data["member"][0])

    # --- PROPERTIES ---
    def get_properties(self, property=None, constraints=None, verbose=True):
        """
        GET properties: without ``property``, the names of the available properties;
        with a property name (e.g. ``country``, ``provider``, ``observedProperty``,
        ``format``, ``predefinedSearchArea``), its values with occurrences, optionally
        restricted by ``constraints``. Use ``.next()`` for further pages.
        """
        data = self._properties_request(property, constraints, None, verbose, 1)
        return PropertiesResult(self, property, constraints, data, verbose=verbose)

    def _properties_request(self, prop, constraints, resumption_token, verbose, page):
        parts = []
        if prop:
            if prop == "predefinedLayer":
                prop = "predefinedSearchArea"
            parts.append(f"property={urllib.parse.quote(prop, safe='')}")
        if constraints is not None:
            parts.append(constraints.to_query(exclude=("includeData", "useCache", "format")))
        if resumption_token:
            parts.append(f"resumptionToken={urllib.parse.quote(resumption_token, safe='')}")
        url = self._url("properties", *parts)
        if verbose:
            print(f"Retrieving page {page}: {self._obfuscate_token(url)}")
        return self._get_json(url)

    # Generic helpers
    def features_to_df(self, features):
        if not features:
            return pd.DataFrame()
        return pd.DataFrame([f.to_dict() for f in features])

    def observations_to_df(self, observations):
        if not observations:
            return pd.DataFrame()
        return pd.DataFrame([o.to_dict() for o in observations])

    def points_to_df(self, observation):
        if not observation or not observation.points:
            return pd.DataFrame(columns=["Time", "Value"])
        return pd.DataFrame(
            [{"Time": p.get("time", {}).get("instant"), "Value": p.get("value")} for p in observation.points])

    def plot_observation(self, obs, title=None):
        if not obs or not obs.points:
            print("No data points available for this observation.")
            return
        times = [datetime.fromisoformat(p["time"]["instant"].replace("Z", "+00:00")) for p in obs.points]
        values = [p["value"] for p in obs.points]
        plt.figure(figsize=(10, 5))
        plt.plot(times, values, "o-", label=obs.observed_property)
        plt.title(title or f"{obs.observed_property} time series")
        plt.xlabel("Date")
        uom = getattr(obs, "uom", "")
        plt.ylabel(f"Value ({uom})" if uom else "Value")
        plt.grid(True)
        plt.legend()
        plt.xticks(rotation=45)
        plt.tight_layout()
        plt.show()

    # --- DOWNLOADS ---
    def create_download(self, download_constraints):
        """PUT: Submit a new download."""
        url = self.base_url + "downloads?" + download_constraints.to_query()

        # Print the URL (safe)
        print(f'DOWNLOAD URL: {self._obfuscate_token(url)}')

        # Make the PUT request
        resp = self._request("PUT", url)

        # Create Download object from response
        download_obj = Download(resp.json(), client=self)

        # Now you can access id and status
        print(f'File "{download_obj.downloadName}" is {download_obj.status}.\nID = "{download_obj.id}"')

        return download_obj

    def get_download_status(self, download_id: str = None, verbose=True):
        """GET: Check status of a download (all or by ID)."""
        if download_id:
            url = self.base_url + f"downloads?id={urllib.parse.quote(download_id, safe='')}"
        else:
            url = self.base_url + "downloads"

        if verbose:
            print(f'STATUS URL: {self._obfuscate_token(url)}')  # always print by default

        data = self._get_json(url)
        downloads_list = [Download(d, client=self) for d in data.get("results", [])]
        return DownloadsCollection(downloads_list)

    def delete_download(self, download_id: str):
        """DELETE a download by its ID."""
        if not download_id:
            raise ValueError("download_id is required")

        url = self.base_url + f"downloads?id={urllib.parse.quote(download_id, safe='')}"
        print(f'Deleting ID "{download_id}" ...\nDELETE URL: {self._obfuscate_token(url)}\"')

        self._request("DELETE", url)

        return DeleteResult(download_id)

    def _wait_for_download(self, download_id, poll_interval=3):
        print("Status: ", end="")
        previous_status = None

        def normalize(status):
            return status if status in ["Submitted", "Started", "Completed"] else "Downloading..."

        while True:
            obj = self.get_download_status(download_id, verbose=False)[0]
            current = normalize(obj.status)

            if current != previous_status:
                print(
                    current if previous_status is None
                    else f" ⟶ {current}",
                    end=""
                )
                previous_status = current

            if obj.status.lower() == "completed":
                print(f"\nDownload link: {obj.locator}")
                return obj

            time.sleep(poll_interval)

    def _save_locator(self, locator, filename=None, save_dir=None):
        save_dir = Path(save_dir) if save_dir else Path.home() / "Downloads"

        if not filename:
            # derive from URL
            filename = Path(urllib.parse.urlparse(locator).path).name

        save_path = save_dir / filename

        # --- Avoid overwriting existing file ---
        if save_path.exists():
            base, ext = save_path.stem, save_path.suffix
            i = 1
            while save_path.exists():
                save_path = save_dir / f"{base} ({i}){ext}"
                i += 1

        response = requests.get(locator, stream=True)
        response.raise_for_status()

        with open(save_path, "wb") as f:
            for chunk in response.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)

        print(f"Download complete!\nFile saved to: {save_path}")
        return save_path

    def save_download(self, download_id, filename=None, save_dir=None):
        obj = self.get_download_status(download_id, verbose=False)[0]

        if obj.status.lower() != "completed":
            raise RuntimeError(
                f'Download "{download_id}" is not completed yet (status: {obj.status})'
            )

        return self._save_locator(
            obj.locator,
            filename=filename,
            save_dir=save_dir
        )

    def create_save_download(self, download_constraints, poll_interval=5,
                             filename=None, save_dir=None):
        download = self.create_download(download_constraints)
        completed = self._wait_for_download(download.id, poll_interval)

        return self.save_download(
            completed.id,
            filename=filename,
            save_dir=save_dir
        )

class _StaticToken:
    """An access token given as is (not refreshed)."""
    def __init__(self, access_token):
        self.access_token = access_token

    def headers(self):
        return {"Authorization": f"Bearer {self.access_token}"}


# Client subclasses
class WHOSClient(DABClient):
    def __init__(self, token=None, view="whos", **kwargs):
        kwargs.setdefault("server_url", WHOS_SERVER)
        super().__init__(token, view, **kwargs)


class HISCentralClient(DABClient):
    def __init__(self, token=None, view="his-central", **kwargs):
        kwargs.setdefault("server_url", HIS_CENTRAL_SERVER)
        super().__init__(token, view, **kwargs)
