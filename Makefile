KDIR ?= /lib/modules/$(shell uname -r)/build
MOUNTDIR := mnt
TARGET_MODULE := osfs

.PHONY: all clean load unload mount umount build exit msg msg_lsmod msg_dmesg modinfo grade

all:
	$(MAKE) -C "$(KDIR)" M="$(CURDIR)" MO="$(CURDIR)/build" modules

clean:
	@if [ -d "$(CURDIR)/build" ]; then \
	    $(MAKE) -C "$(KDIR)" M="$(CURDIR)" MO="$(CURDIR)/build" clean; \
	fi

load:
	sudo insmod "$(CURDIR)/build/$(TARGET_MODULE).ko"

unload:
	sudo rmmod "$(TARGET_MODULE)"

mount:
	mkdir -p "$(MOUNTDIR)"
	sudo mount -t osfs none "$(MOUNTDIR)"

umount:
	sudo umount "$(MOUNTDIR)"

build:
	$(MAKE) clean
	$(MAKE) all
	$(MAKE) load
	$(MAKE) mount

exit:
	$(MAKE) umount
	$(MAKE) unload

msg:
	@lsmod | grep -i osfs || echo "osfs module is not loaded"
	@sudo dmesg | grep -i osfs | tail -n 10
	
modinfo:
	@modinfo "$(CURDIR)/build/$(TARGET_MODULE).ko"

STEP ?=
VERBOSE ?= 0
grade: export GRADER_STEPS := $(strip $(STEP))
grade:
	@set -f; ./grade.sh $$GRADER_STEPS $(if $(filter 1,$(VERBOSE)),-v)
