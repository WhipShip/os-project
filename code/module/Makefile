obj-m := cartap.o
ccflags-y := -Wall -Wextra

KDIR ?= /lib/modules/$(shell uname -r)/build
PWD := $(shell pwd)

all:
	$(MAKE) -C $(KDIR) M=$(PWD) modules

clean:
	$(MAKE) -C $(KDIR) M=$(PWD) clean
	rm -f test_proto

test:
	$(CC) -std=c11 -Wall -Wextra -Werror -O2 test_proto.c -o test_proto
	./test_proto
