from amitools.vamos.lib.boopsi import call_hook


class HookMixin:
    """utility.library hook LVOs (fd banner: hook functions)."""

    def CallHookPkt(self, ctx, hook, obj, message):
        return call_hook(ctx, hook, obj, message)
