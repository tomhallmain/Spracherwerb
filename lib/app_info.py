"""The application's identity, for key storage and network clients."""


class AppInfo:
    SERVICE_NAME = "MyPersonalApplicationsService"
    APP_IDENTIFIER = "Spracherwerb"
    #: Identifiers this app has used before. Key material is filed per
    #: identifier, so a rename orphans the old keys and everything encrypted
    #: under them -- an old name listed here keeps scripts/key_material.py
    #: reporting and backing it up.
    LEGACY_APP_IDENTIFIERS = ()
