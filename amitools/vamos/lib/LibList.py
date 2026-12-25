from .AslLibrary import AslLibrary
from .DiskfontLibrary import DiskfontLibrary
from .IFFParseLibrary import IFFParseLibrary
from .IconLibrary import IconLibrary
from .DatatypesLibrary import DatatypesLibrary
from .WorkbenchLibrary import WorkbenchLibrary
from .KeyMapLibrary import KeyMapLibrary
from .GadToolsLibrary import GadToolsLibrary
from .LayersLibrary import LayersLibrary
from .DosLibrary import DosLibrary
from .BsdSocketLibrary import BsdSocketLibrary
from .ExecLibrary import ExecLibrary
from .ExpansionLibrary import ExpansionLibrary
from .GraphicsLibrary import GraphicsLibrary
from .IntuitionLibrary import IntuitionLibrary
from .LocaleLibrary import LocaleLibrary
from .MathFFPLibrary import MathFFPLibrary
from .MathIEEEDoubBasLibrary import MathIEEEDoubBasLibrary
from .MathIEEEDoubTransLibrary import MathIEEEDoubTransLibrary
from .MathIEEESingBasLibrary import MathIEEESingBasLibrary
from .MathIEEESingTransLibrary import MathIEEESingTransLibrary
from .MathTransLibrary import MathTransLibrary
from .UtilityLibrary import UtilityLibrary
from .VamosTestLibrary import VamosTestLibrary

# device implementations live in the DevList (amitools.vamos.dev.DevList)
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
