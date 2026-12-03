# TermsAPI (Blue-Cloud)
from .dab_py import Term, Terms, TermsAPI

# DABClient (OM API)
from .om_api import (DABClient, WHOSClient, HISCentralClient, Feature, Observation,
                     Download, PropertiesResult)
from .constraints import Constraints, DownloadConstraints
from .auth import KeycloakAuth, AuthenticationError

__version__ = "1.2.0"

# Define what users can import directly
__all__ = [
    "Term",
    "Terms",
    "TermsAPI",
    "DABClient",
    "WHOSClient",
    "HISCentralClient",
    "Feature",
    "Observation",
    "Download",
    "PropertiesResult",
    "Constraints",
    "DownloadConstraints",
    "KeycloakAuth",
    "AuthenticationError",
]
