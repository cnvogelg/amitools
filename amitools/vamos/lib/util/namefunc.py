from amitools.vamos.libstructs import MessageStruct, NamedObjectStruct
from amitools.vamos.libtypes import TagList
from amitools.vamos.log import log_utility

# AllocNamedObjectA() tags, see <utility/name.h>
ANO_NameSpace = 4000
ANO_UserSpace = 4001
ANO_Priority = 4002
ANO_Flags = 4003

# NameSpace flags, see <utility/name.h>
NSF_NODUPS = 1 << 0
NSF_CASE = 1 << 1

# Message.mn_Node.ln_Name offset, used by RemNamedObject()
_LN_NAME_OFF = (
    MessageStruct.sdef.find_field_def_by_name("mn_Node")
    .type.sdef.find_field_def_by_name("ln_Name")
    .offset
)


class NameSpace:
    """a private utility.library name space (never exposed to the guest)"""

    def __init__(self, flags=0):
        self.flags = flags
        self.objects = []


class NamedObject:
    """private bookkeeping for a guest ``struct NamedObject``"""

    def __init__(self, obj_mem, name_mem, user_mem, own_space, priority):
        self.addr = obj_mem.addr
        self.obj_mem = obj_mem
        self.name_mem = name_mem
        self.user_mem = user_mem
        self.own_space = own_space
        self.priority = priority
        self.parent_space = None
        self.use_count = 1
        self.free_message = 0


class NamedObjectMixin:
    """utility.library named object LVOs (fd banner: name spaces)."""

    def AddNamedObject(self, ctx, name_space, object):
        if object == 0:
            return 0
        no = self.named_objects.get(object)
        if no is None:
            log_utility.warning("AddNamedObject: unknown object @%08x", object)
            return 0
        # an object already in a name space cannot be added again
        if no.parent_space is not None:
            return 0
        ns = self._get_space(name_space)
        if ns is None:
            return 0
        if ns.flags & NSF_NODUPS:
            name = self._name_of(ctx, no)
            for other in ns.objects:
                if self._name_eq(ctx, ns, other, name):
                    return 0
        self._insert_object(ns, no)
        no.parent_space = ns
        log_utility.info("AddNamedObject(object=%08x) => ok", object)
        return 1

    def AllocNamedObjectA(self, ctx, name, tag_list_addr):
        if name == 0:
            return 0
        name_str = ctx.mem.r_cstr(name)
        tl = TagList(ctx.mem, tag_list_addr) if tag_list_addr else None

        def tag_data(tag, default):
            return tl.get_tag_data(tag, default) if tl is not None else default

        has_ns = tag_data(ANO_NameSpace, 0)
        user_size = tag_data(ANO_UserSpace, 0)
        priority = tag_data(ANO_Priority, 0) & 0xFF
        if priority >= 0x80:
            priority -= 0x100
        flags = tag_data(ANO_Flags, 0)

        alloc = ctx.alloc
        obj_mem = alloc.alloc_astruct(NamedObjectStruct, label="NamedObject")
        name_mem = alloc.alloc_cstr(name_str, label="NamedObjectName")
        user_mem = None
        if user_size:
            user_mem = alloc.alloc_memory(user_size, label="NamedObjectUser")
        own_space = NameSpace(flags) if has_ns else None
        no = NamedObject(obj_mem, name_mem, user_mem, own_space, priority)
        ctx.mem.w32(obj_mem.addr, user_mem.addr if user_mem else 0)
        self.named_objects[obj_mem.addr] = no
        log_utility.info('AllocNamedObjectA(name="%s") => %08x', name_str, obj_mem.addr)
        return obj_mem.addr

    def AttemptRemNamedObject(self, ctx, object):
        if object == 0:
            return 0
        no = self.named_objects.get(object)
        if no is None:
            return 0
        if no.use_count > 1:
            log_utility.info("AttemptRemNamedObject(object=%08x) => busy", object)
            return 0
        self.RemNamedObject(ctx, object, 0)
        log_utility.info("AttemptRemNamedObject(object=%08x) => removed", object)
        return 1

    def FindNamedObject(self, ctx, name_space, name, last_object):
        ns = self._get_space(name_space)
        if ns is None:
            return 0
        # name == NULL enumerates every object in the space
        if name == 0:
            start = 0
            if last_object:
                last = self.named_objects.get(last_object)
                if last in ns.objects:
                    start = ns.objects.index(last) + 1
            if start < len(ns.objects):
                return ns.objects[start].addr
            return 0
        name_str = ctx.mem.r_cstr(name)
        start = 0
        if last_object:
            last = self.named_objects.get(last_object)
            if last in ns.objects:
                start = ns.objects.index(last) + 1
        for no in ns.objects[start:]:
            if self._name_eq(ctx, ns, no, name_str):
                no.use_count += 1
                log_utility.info(
                    'FindNamedObject(name="%s") => %08x', name_str, no.addr
                )
                return no.addr
        return 0

    def FreeNamedObject(self, ctx, object):
        if object == 0:
            return
        no = self.named_objects.pop(object, None)
        if no is None:
            return
        if no.parent_space is not None:
            no.parent_space.objects.remove(no)
            no.parent_space = None
        if no.user_mem is not None:
            ctx.alloc.free_memory(no.user_mem)
        ctx.alloc.free_cstr(no.name_mem)
        no.obj_mem.free()
        log_utility.info("FreeNamedObject(object=%08x)", object)

    def NamedObjectName(self, ctx, object):
        if object == 0:
            return 0
        no = self.named_objects.get(object)
        if no is None:
            return 0
        return no.name_mem.addr

    def ReleaseNamedObject(self, ctx, object):
        if object == 0:
            return
        no = self.named_objects.get(object)
        if no is None:
            return
        no.use_count -= 1
        if no.use_count == 0 and no.free_message:
            self.RemNamedObject(ctx, object, 0)

    def RemNamedObject(self, ctx, object, message):
        if object == 0:
            return
        no = self.named_objects.get(object)
        if no is None:
            return
        ns = no.parent_space
        if ns is None:
            # not in any name space: nothing to remove
            return
        if message:
            if no.free_message == 0:
                # queue the message and mark the object for removal
                ctx.mem.w32(message + _LN_NAME_OFF, object)
                no.free_message = message
            else:
                # a message is already queued: reply this one with NULL
                ctx.mem.w32(message + _LN_NAME_OFF, 0)
                self._reply_message(ctx, message)
        if no.use_count == 0:
            self._remove_object(ctx, no)

    # ----- internal -----

    def _get_root_space(self):
        if self.root_namespace is None:
            self.root_namespace = NameSpace()
        return self.root_namespace

    def _get_space(self, name_space):
        if name_space == 0:
            return self._get_root_space()
        no = self.named_objects.get(name_space)
        if no is None:
            return None
        return no.own_space

    def _name_of(self, ctx, no):
        return ctx.mem.r_cstr(no.name_mem.addr)

    def _name_eq(self, ctx, ns, no, name):
        obj_name = self._name_of(ctx, no)
        if ns.flags & NSF_CASE:
            return obj_name == name
        return obj_name.lower() == name.lower()

    def _insert_object(self, ns, no):
        # highest priority first, like exec's Enqueue()
        idx = len(ns.objects)
        for i, other in enumerate(ns.objects):
            if other.priority < no.priority:
                idx = i
                break
        ns.objects.insert(idx, no)

    def _remove_object(self, ctx, no):
        if no.parent_space is not None:
            no.parent_space.objects.remove(no)
            no.parent_space = None
        if no.free_message:
            message = no.free_message
            no.free_message = 0
            self._reply_message(ctx, message)

    def _reply_message(self, ctx, message):
        exec_lib = ctx.proxies.get_exec_lib_proxy()
        exec_lib.ReplyMsg(message)
