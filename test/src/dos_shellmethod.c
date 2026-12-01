/*
 * Exercise the shell interface hook from dos.library V47 through
 * DoShellMethodTagList() (see RKRM AmigaDOS "Setting the Shell Interface
 * Hook" and dos/shell.h).
 *
 * The program is meant to be run from an extended (V47) shell: that shell
 * installs cle_Hook into the calling process's CLI, which dos.library then
 * calls.  The output is deterministic so a test can assert it.
 */

#include <dos/dos.h>
#include <exec/lists.h>
#include <proto/dos.h>
#include <proto/exec.h>
#include <utility/tagitem.h>
#include <string.h>

#if defined(__AROS__) || defined(__SASC)
/*
 * The AROS and SAS/C headers used by the other test flavors predate the V47
 * shell interface (no dos/shell.h, no DoShellMethodTagList), so build a stub
 * here.  The shell-method tests skip these flavors; the stub only keeps the
 * shared test build green.
 */
int main(void)
{
  return 0;
}

#else /* AmigaOS 3.2 NDK */

#include <dos/shell.h>

#define LINE_ONE "shellmethod-one"
#define LINE_TWO "shellmethod-two"

/* walk the shell's history (struct MinList of struct HistoryNode) */

static int history_count(struct MinList *hist)
{
  struct MinNode *n;
  int count = 0;
  if (hist == NULL)
    return -1;
  for (n = (struct MinNode *)hist->mlh_Head; n->mln_Succ != NULL;
       n = (struct MinNode *)n->mln_Succ)
    count++;
  return count;
}

static int history_has(struct MinList *hist, const char *line)
{
  struct MinNode *n;
  if (hist == NULL)
    return 0;
  for (n = (struct MinNode *)hist->mlh_Head; n->mln_Succ != NULL;
       n = (struct MinNode *)n->mln_Succ) {
    struct HistoryNode *hn = (struct HistoryNode *)n;
    if (hn->hn_Line != NULL && strcmp((const char *)hn->hn_Line, line) == 0)
      return 1;
  }
  return 0;
}

static APTR add_history(const char *line)
{
  struct TagItem tags[2];
  tags[0].ti_Tag = SHELL_ADDH_LINE;
  tags[0].ti_Data = (ULONG)line;
  tags[1].ti_Tag = TAG_DONE;
  tags[1].ti_Data = 0;
  return DoShellMethodTagList(SHELL_METH_ADDHIST, tags);
}

static void print_bool(const char *name, APTR value)
{
  Printf("%s: %s\n", (ULONG)name, value ? "yes" : "no");
}

int main(void)
{
  ULONG *methods;
  struct MinList *hist;
  APTR r;
  int i;
  char code[5];

  /* SHELL_METH_METHODS: a 0L terminated array of the supported methods */
  methods = (ULONG *)DoShellMethodTagList(SHELL_METH_METHODS, NULL);
  if (methods == NULL) {
    Printf("methods: none (IoErr=%ld)\n", (LONG)IoErr());
    return 1;
  }
  Printf("methods:");
  for (i = 0; methods[i] != 0; i++) {
    ULONG m = methods[i];
    code[0] = (m >> 24) & 0xff;
    code[1] = (m >> 16) & 0xff;
    code[2] = (m >> 8) & 0xff;
    code[3] = m & 0xff;
    code[4] = 0;
    Printf(" %s", (ULONG)code);
  }
  Printf("\n");

  /* start from a known-empty history */
  r = DoShellMethodTagList(SHELL_METH_CLRHIST, NULL);
  print_bool("clear", r);

  print_bool("add-one", add_history(LINE_ONE));
  print_bool("add-two", add_history(LINE_TWO));

  hist = (struct MinList *)DoShellMethodTagList(SHELL_METH_GETHIST, NULL);
  Printf("count: %ld\n", (LONG)history_count(hist));
  print_bool("has-one", (APTR)history_has(hist, LINE_ONE));
  print_bool("has-two", (APTR)history_has(hist, LINE_TWO));

  /* and erase it again */
  r = DoShellMethodTagList(SHELL_METH_CLRHIST, NULL);
  print_bool("clear-again", r);
  hist = (struct MinList *)DoShellMethodTagList(SHELL_METH_GETHIST, NULL);
  Printf("count-again: %ld\n", (LONG)history_count(hist));

  return 0;
}

#endif
