from amitools.vamos.libcore import LibImpl

from .util.datefunc import DateMixin
from .util.hookfunc import HookMixin
from .util.intfunc import IntMixin
from .util.miscfunc import MiscMixin
from .util.namefunc import NamedObjectMixin
from .util.printffunc import PrintfMixin
from .util.strfunc import StringMixin
from .util.tagfunc import TagMixin


class UtilityLibrary(
    IntMixin,
    StringMixin,
    TagMixin,
    DateMixin,
    HookMixin,
    NamedObjectMixin,
    MiscMixin,
    PrintfMixin,
    LibImpl,
):
    """the ``utility.library`` implementation.

    the LVO groups live in topic mixins (``lib/util/``); this class only
    carries the lifecycle and the shared state (the named object registry and
    the unique id counter).
    """

    def __init__(self):
        super().__init__()
        # these helpers keep state only in the Python process and may be used
        # before setup_lib() (e.g. by tests or a bare LibProxy)
        self.last_unique_id = 0
        self.named_objects = {}
        self.root_namespace = None

    def setup_lib(self, ctx, base_addr):
        self.ctx = ctx
        self.mem = ctx.mem
        self.alloc = ctx.alloc
        self.last_unique_id = 0
        self.named_objects = {}
        self.root_namespace = None

    def finish_lib(self, ctx):
        # free any named objects the guest did not release itself
        for addr in list(self.named_objects.keys()):
            self.FreeNamedObject(ctx, addr)
        self.named_objects = {}
        self.root_namespace = None
