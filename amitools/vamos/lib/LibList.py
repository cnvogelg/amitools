from .ConsoleDevice import ConsoleDevice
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
from amitools.vamos.dev.InputDevice import InputDevice
from .GraphicsLibrary import GraphicsLibrary
from .IntuitionLibrary import IntuitionLibrary
from .LocaleLibrary import LocaleLibrary
from .MathFFPLibrary import MathFFPLibrary
from .MathIEEEDoubBasLibrary import MathIEEEDoubBasLibrary
from .MathIEEEDoubTransLibrary import MathIEEEDoubTransLibrary
from .MathIEEESingBasLibrary import MathIEEESingBasLibrary
from .MathIEEESingTransLibrary import MathIEEESingTransLibrary
from .MathTransLibrary import MathTransLibrary
from .TimerDevice import TimerDevice
from .TrackdiskDevice import TrackdiskDevice
from .UtilityLibrary import UtilityLibrary
from .VamosTestLibrary import VamosTestLibrary
from amitools.vamos.dev.VamosTestDevice import VamosTestDevice

vamos_libs = {
    "console.device": ConsoleDevice,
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
    "input.device": InputDevice,
    "graphics.library": GraphicsLibrary,
    "intuition.library": IntuitionLibrary,
    "locale.library": LocaleLibrary,
    "mathffp.library": MathFFPLibrary,
    "mathieeedoubbas.library": MathIEEEDoubBasLibrary,
    "mathieeedoubtrans.library": MathIEEEDoubTransLibrary,
    "mathieeesingbas.library": MathIEEESingBasLibrary,
    "mathieeesingtrans.library": MathIEEESingTransLibrary,
    "mathtrans.library": MathTransLibrary,
    "timer.device": TimerDevice,
    "trackdisk.device": TrackdiskDevice,
    "utility.library": UtilityLibrary,
    "vamostest.library": VamosTestLibrary,
    "vamostestdev.device": VamosTestDevice,
}
