import warnings
from urllib.parse import quote


def _encode(value):
    if isinstance(value, bool):
        value = str(value).lower()
    return quote(str(value), safe="")


class Constraints:
    """
    DAB O&M API constraints for properties, features and observations queries.
    Only the parameters that are set are sent.

    bbox : tuple (south, west, north, east)
    predefinedSearchArea : identifier of a predefined spatial extent (alternative to bbox);
        ``predefinedLayer`` is kept as a deprecated alias.
    includeData, useCache, format : apply to observations (and downloads).
    """
    def __init__(
        self,
        bbox=None,
        observedProperty=None,
        ontology=None,
        country=None,
        provider=None,
        feature=None,
        localFeatureIdentifier=None,
        featureName=None,
        observationIdentifier=None,
        beginPosition=None,
        endPosition=None,
        spatialRelation=None,
        predefinedSearchArea=None,
        predefinedLayer=None,
        timeInterpolation=None,
        intendedObservationSpacing=None,
        aggregationDuration=None,
        includeData=None,
        useCache=None,
        limit=None,
        format=None
    ):
        if predefinedLayer and not predefinedSearchArea:
            warnings.warn("predefinedLayer is deprecated: use predefinedSearchArea",
                          DeprecationWarning, stacklevel=2)
            predefinedSearchArea = predefinedLayer
        self.bbox = bbox
        self.observedProperty = observedProperty
        self.ontology = ontology
        self.country = country
        self.provider = provider
        self.feature = feature
        self.localFeatureIdentifier = localFeatureIdentifier
        self.featureName = featureName
        self.observationIdentifier = observationIdentifier
        self.beginPosition = beginPosition
        self.endPosition = endPosition
        self.spatialRelation = spatialRelation
        self.predefinedSearchArea = predefinedSearchArea
        self.timeInterpolation = timeInterpolation
        self.intendedObservationSpacing = intendedObservationSpacing
        self.aggregationDuration = aggregationDuration
        self.includeData = includeData
        self.useCache = useCache
        self.limit = limit
        self.format = format

    @property
    def predefinedLayer(self):
        """Deprecated alias for predefinedSearchArea."""
        return self.predefinedSearchArea

    @predefinedLayer.setter
    def predefinedLayer(self, value):
        self.predefinedSearchArea = value

    # Parameters sent as name=value when set (bbox is handled separately).
    _STRING_PARAMS = (
        "observedProperty", "ontology", "country", "provider", "feature",
        "localFeatureIdentifier", "featureName", "observationIdentifier",
        "beginPosition", "endPosition", "spatialRelation", "predefinedSearchArea",
        "timeInterpolation", "intendedObservationSpacing", "aggregationDuration",
    )
    _BOOLEAN_PARAMS = ("includeData", "useCache")

    def to_params(self):
        """Return the set parameters as a list of (name, value) pairs."""
        params = []
        if self.bbox:
            south, west, north, east = self.bbox
            params += [("west", west), ("south", south), ("east", east), ("north", north)]
        for name in self._STRING_PARAMS:
            value = getattr(self, name)
            if value:
                params.append((name, value))
        for name in self._BOOLEAN_PARAMS:
            value = getattr(self, name)
            if value is not None:
                params.append((name, bool(value)))
        if self.limit is not None:
            params.append(("limit", self.limit))
        if self.format:
            params.append(("format", self.format))
        return params

    def to_query(self, exclude=()):
        """Build the URL query string (URL-encoded) including only set parameters."""
        return "&".join(f"{name}={_encode(value)}"
                        for name, value in self.to_params() if name not in exclude)


class DownloadConstraints(Constraints):
    """
    Extends Constraints with download-specific parameters:
    asynchDownloadName, eMailNotifications (useCache is inherited).
    """
    def __init__(
        self,
        base_constraints: Constraints = None,
        asynchDownloadName=None,
        eMailNotifications=None,
        useCache=None,
        **kwargs
    ):
        if base_constraints:
            base = {k: v for k, v in base_constraints.__dict__.items()
                    if k not in ("asynchDownloadName", "eMailNotifications")}
            base.update(kwargs)
            super().__init__(**base)
        else:
            super().__init__(**kwargs)
        if useCache is not None:
            self.useCache = useCache

        self.asynchDownloadName = asynchDownloadName
        self.eMailNotifications = eMailNotifications

    def to_params(self):
        params = [(k, v) for k, v in super().to_params() if k != "includeData"]
        if self.asynchDownloadName:
            params.append(("asynchDownloadName", self.asynchDownloadName))
        if self.eMailNotifications is not None:
            params.append(("eMailNotifications", bool(self.eMailNotifications)))
        return params
