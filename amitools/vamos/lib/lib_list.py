from .asl_library import AslLibrary
from .diskfont_library import DiskfontLibrary
from .iffparse_library import IFFParseLibrary
from .icon_library import IconLibrary
from .datatypes_library import DatatypesLibrary
from .workbench_library import WorkbenchLibrary
from .keymap_library import KeyMapLibrary
from .gadtools_library import GadToolsLibrary
from .layers_library import LayersLibrary
from .dos_library import DosLibrary
from .bsdsocket_library import BsdSocketLibrary
from .exec_library import ExecLibrary
from .expansion_library import ExpansionLibrary
from .graphics_library import GraphicsLibrary
from .intuition_library import IntuitionLibrary
from .locale_library import LocaleLibrary
from .math.ffp import MathFFPLibrary
from .math.ieee_doub_bas import MathIEEEDoubBasLibrary
from .math.ieee_doub_trans import MathIEEEDoubTransLibrary
from .math.ieee_sing_bas import MathIEEESingBasLibrary
from .math.ieee_sing_trans import MathIEEESingTransLibrary
from .math.trans import MathTransLibrary
from .utility_library import UtilityLibrary
from .vamos_test_library import VamosTestLibrary

# device implementations live in the DevList (amitools.vamos.dev.dev_list)
vamos_libs = {
    "bsdsocket.library": BsdSocketLibrary,
    "asl.library": AslLibrary,
    "diskfont.library": DiskfontLibrary,
    "iffparse.library": IFFParseLibrary,
    "icon.library": IconLibrary,
    "datatypes.library": DatatypesLibrary,
    "workbench.library": WorkbenchLibrary,
    "keymap.library": KeyMapLibrary,
    "gadtools.library": GadToolsLibrary,
    "layers.library": LayersLibrary,
    "dos.library": DosLibrary,
    "exec.library": ExecLibrary,
    "expansion.library": ExpansionLibrary,
    "graphics.library": GraphicsLibrary,
    "intuition.library": IntuitionLibrary,
    "locale.library": LocaleLibrary,
    "mathffp.library": MathFFPLibrary,
    "mathieeedoubbas.library": MathIEEEDoubBasLibrary,
    "mathieeedoubtrans.library": MathIEEEDoubTransLibrary,
    "mathieeesingbas.library": MathIEEESingBasLibrary,
    "mathieeesingtrans.library": MathIEEESingTransLibrary,
    "mathtrans.library": MathTransLibrary,
    "utility.library": UtilityLibrary,
    "vamostest.library": VamosTestLibrary,
}
