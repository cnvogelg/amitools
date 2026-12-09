"""The internal ``Execute`` command.

Runs a script file in the calling shell.  The shell runs a file whose ``s``
protection bit is set (or an explicit ``execute``) by starting a command named
``Execute``; this command then opens the script and points the shell's
``cli_CurrentInput`` at it, so the shell reads and runs the script's lines and
restores its standard input once the script is exhausted.

AmigaOS 3.2 ships a built-in ``Execute``; the 2.x-3.1.4 shells do not and rely
on an external ``C:Execute`` on the command path.  Registering this resident
provides that command out of the box.  On 3.2 the shell registers its own
built-in later (``AddSegment`` prepends), so ``FindSegment`` finds it first and
this command stays dormant.

The 2.x-3.1 shells (up to ``Shell-Seg-40.2``) read command lines straight from
the live input and, once a command returns, re-select ``cli_CurrentInput`` and
skip to the end of the current line.  Since the script is the current input by
then, that skip would eat the script's first line; a leading newline (see
``main``) absorbs it.  The later shells (45.7+) copy each line into their own
buffer first, so the extra empty line is simply ignored.
"""

from amitools.vamos.libstructs.dos import CLIStruct

# MODE_OLDFILE (dos/dos.h)
MODE_OLDFILE = 1005

# the return code the real C:Execute uses when it cannot open the script
RETURN_ERROR = 20

# pushed back in front of the script (see main)
NEWLINE = 10


def parse_script_name(arg_line):
    """the script file named by the command line, with quotes stripped.

    The shell runs a script through ``Execute`` with the (locked) path quoted
    (``"work:script"``), while a user typed ``execute`` passes a plain name.
    """
    text = (arg_line or "").strip()
    if not text:
        return None
    if text[0] == '"':
        end = text.find('"', 1)
        if end == -1:
            return None
        return text[1:end]
    return text.split(None, 1)[0]


def main(ctx, arg_line, prog_name):
    name = parse_script_name(arg_line)
    if not name:
        ctx.stderr.writeln("Execute: no file specified")
        return RETURN_ERROR
    fh_bptr = ctx.dos.Open(name, MODE_OLDFILE)
    if not fh_bptr:
        io_err = ctx.dos.IoErr()
        ctx.stderr.writeln('Execute: can\'t open "%s" (err=%d)' % (name, io_err))
        return RETURN_ERROR
    cli_addr = ctx.dos.Cli()
    if cli_addr:
        cli = CLIStruct(ctx.mem, cli_addr)
        # store the script as the shell's current input: a plain SelectInput()
        # only updates pr_CIS, but the shell reads from cli_CurrentInput
        cli.cli_CurrentInput.aptr = fh_bptr << 2
        # The 2.x-3.1 shells finish a command by re-selecting cli_CurrentInput
        # and skipping to the end of the current line.  The script is selected
        # now, so that skip would swallow its first line and the shell would see
        # EOF.  Seed a leading newline so the skip stops immediately.  The
        # 45.7+ shells buffer each line and simply see an empty first line.
        ctx.dos.UnGetC(fh_bptr, NEWLINE)
    return 0
