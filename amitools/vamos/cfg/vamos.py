"""the ``vamos`` tool parser.

``VamosMainParser`` is the machine/runtime configuration
(:class:`~amitools.vamos.cfg.VamosRuntimeParser`) plus the ``vamos`` run-mode
selection: ``vamos`` runs a single mode (proc/shell/test) chosen from the
command line, so its process section keeps the mode-selection arguments
(``-x``/``-X``/``-M``/``-R`` and the command itself).  ``vamosd`` gets its
command from each connection instead and builds on the runtime parser
directly.
"""

from .runtime import VamosRuntimeParser


class VamosMainParser(VamosRuntimeParser):
    def __init__(self, debug=None, *args, **kwargs):
        VamosRuntimeParser.__init__(self, debug, *args, mode_args=True, **kwargs)
