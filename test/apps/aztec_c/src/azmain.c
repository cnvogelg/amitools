/*
 * azmain.c - call the hand-written assembler module azlib.asm and print
 * the value it returns.
 */

#include <stdio.h>

extern int az_value(void);

int main(void)
{
	printf("az_value=%d\n", az_value());
	return 0;
}
