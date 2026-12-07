"""Python re-implementation of the JDownloader plugin API.

Method names follow the Java originals (camelCase) on purpose, so that
plugins translated from JDownloader read almost line by line like the
source and the translation can be automated.
"""

from .browser import Browser, Request, URLConnection
from .captcha import CaptchaChallenge, CaptchaSolver, CaptchaType
from .encoding import Encoding, format_size, parse_size
from .errors import (AbortedException, AccountInvalidException, AccountRequiredException,
                     AccountUnavailableException, LinkStatus, PluginException)
from .form import Form, InputField, MethodType
from .link import Account, AccountInfo, AccountType, AvailableStatus, DownloadLink, FilePackage
from .plugin import CryptedLink, DownloadInterface, Plugin, PluginEnvironment, PluginForDecrypt, PluginForHost
from .regex import Regex, quote

__all__ = [name for name in dir() if not name.startswith("_")]
