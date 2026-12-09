#include <linux/module.h>
#define INCLUDE_VERMAGIC
#include <linux/build-salt.h>
#include <linux/elfnote-lto.h>
#include <linux/vermagic.h>
#include <linux/compiler.h>

BUILD_SALT;
BUILD_LTO_INFO;

MODULE_INFO(vermagic, VERMAGIC_STRING);
MODULE_INFO(name, KBUILD_MODNAME);

__visible struct module __this_module
__section(".gnu.linkonce.this_module") = {
	.name = KBUILD_MODNAME,
	.init = init_module,
#ifdef CONFIG_MODULE_UNLOAD
	.exit = cleanup_module,
#endif
	.arch = MODULE_ARCH_INIT,
};

#ifdef CONFIG_RETPOLINE
MODULE_INFO(retpoline, "Y");
#endif

static const struct modversion_info ____versions[]
__used __section("__versions") = {
	{ 0x24d702c7, "module_layout" },
	{ 0x397da073, "register_netdevice" },
	{ 0x7f2b9809, "kobject_put" },
	{ 0x2f2c95c4, "flush_work" },
	{ 0x2d3385d3, "system_wq" },
	{ 0x9f703e67, "kmalloc_caches" },
	{ 0xeb233a45, "__kmalloc" },
	{ 0x1fdc7df2, "_mcount" },
	{ 0xb5b54b34, "_raw_spin_unlock" },
	{ 0x98cf60b3, "strlen" },
	{ 0x3854774b, "kstrtoll" },
	{ 0xc7a4fbed, "rtnl_lock" },
	{ 0xc3690fc, "_raw_spin_lock_bh" },
	{ 0x12a4e128, "__arch_copy_from_user" },
	{ 0xe5a8e7a0, "tty_devnum" },
	{ 0x3c3ff9fd, "sprintf" },
	{ 0x15ba50a6, "jiffies" },
	{ 0xd75a756d, "tty_unregister_ldisc" },
	{ 0xe2d5255a, "strcmp" },
	{ 0x9b389fb0, "kobject_create_and_add" },
	{ 0x8c8d1953, "__netdev_alloc_skb" },
	{ 0xdcb764ad, "memset" },
	{ 0x911299ce, "netif_rx_ni" },
	{ 0x91bdaa4c, "netif_tx_wake_queue" },
	{ 0x4b0a3f52, "gic_nonsecure_priorities" },
	{ 0x8e67424e, "free_netdev" },
	{ 0x9166fada, "strncpy" },
	{ 0x2cec7df0, "dev_close" },
	{ 0x54740038, "kfree_skb_reason" },
	{ 0x1708e5a8, "alloc_candev_mqs" },
	{ 0xc6cbbc89, "capable" },
	{ 0x4c9f0cc0, "unregister_candev" },
	{ 0xa916b694, "strnlen" },
	{ 0x6cbbfc54, "__arch_copy_to_user" },
	{ 0xe46021ca, "_raw_spin_unlock_bh" },
	{ 0x3ea1b6e4, "__stack_chk_fail" },
	{ 0x92997ed8, "_printk" },
	{ 0x1e49e99f, "cpu_hwcaps" },
	{ 0x31909811, "cpu_hwcap_keys" },
	{ 0xcbd4898c, "fortify_panic" },
	{ 0xcc5005fe, "msleep_interruptible" },
	{ 0xf9873a52, "kmem_cache_alloc_trace" },
	{ 0xba8fbd64, "_raw_spin_lock" },
	{ 0x3ae8d179, "tty_hangup" },
	{ 0xc3055d20, "usleep_range_state" },
	{ 0xb8e35439, "kernel_kobj" },
	{ 0x37a0cba, "kfree" },
	{ 0x4829a47e, "memcpy" },
	{ 0xc5b6f236, "queue_work_on" },
	{ 0x4a71176f, "tty_mode_ioctl" },
	{ 0xa7771cab, "sysfs_create_file_ns" },
	{ 0x38224247, "tty_register_ldisc" },
	{ 0xeb7d434d, "skb_put" },
	{ 0x14b89635, "arm64_const_caps_ready" },
	{ 0x6e720ff2, "rtnl_unlock" },
	{ 0x9e7d6bd0, "__udelay" },
	{ 0x88db9f48, "__check_object_size" },
};

MODULE_INFO(depends, "can-dev");


MODULE_INFO(srcversion, "AF0F5DB4EAD6D1446B6E328");
