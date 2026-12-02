# A small Aztec makefile exercising dependency resolution.
#
# Note: the real Aztec make program does not run under vamos yet (its recipe
# execution crashes), so the tests only check the dependency graph with
# `make -n`; this file is kept as the example that would build the program.

CFLAGS=-Iaz:include

hello: hello.o
	ln -o hello hello.o -lmf -lc

hello.o: hello.c
	cc $(CFLAGS) -o hello.o hello.c
