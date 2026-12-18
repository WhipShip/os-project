// SPDX-License-Identifier: GPL-2.0
/*
 * CarTap: read-only SocketCAN line discipline driver (N_DEVELOPMENT = 29).
 *
 * The ESP32 (or feed.py) sends one 34-byte text line per CAN frame over a
 * serial port. This driver collects the bytes into lines, checks them with
 * cartap_parse_line() and hands every valid frame to Linux as interface can0.
 * It also keeps a silence watchdog, CAN error states, ethtool -S counters
 * and /proc/cartap/blackbox, a copy of the last 256 frames.
 */

#include <linux/atomic.h>
#include <linux/can.h>
#include <linux/can/dev.h>
#include <linux/can/error.h>
#include <linux/errno.h>
#include <linux/ethtool.h>
#include <linux/init.h>
#include <linux/jiffies.h>
#include <linux/kernel.h>
#include <linux/ktime.h>
#include <linux/module.h>
#include <linux/netdevice.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <linux/spinlock.h>
#include <linux/string.h>
#include <linux/time64.h>
#include <linux/timer.h>
#include <linux/tty.h>
#include <linux/tty_ldisc.h>

#include "cartap_proto.h"

#define CARTAP_BB_SIZE 256 /* frames kept in /proc/cartap/blackbox */

static unsigned int watchdog_ms = 1000;
module_param(watchdog_ms, uint, 0644);
MODULE_PARM_DESC(watchdog_ms, "Silence watchdog timeout in milliseconds (default 1000)");

static unsigned short blackbox_mode = 0444;
module_param(blackbox_mode, ushort, 0444);
MODULE_PARM_DESC(blackbox_mode, "Permissions for /proc/cartap/blackbox (default 0444, 0400 in a car)");

/* One per attached serial port. Allocated together with the can0 netdev. */
struct cartap {
	struct can_priv can; /* Must be first member for alloc_candev/SocketCAN */
	struct net_device *dev;
	struct timer_list wd_timer;

	spinlock_t lock; /* protects closing, running, carrier_lost */
	bool closing;
	bool running;
	bool carrier_lost;

	char line_buf[CARTAP_LINE_PAYLOAD_LEN + 1];
	size_t line_len;
	bool line_overrun;

	u32 last_esp32_drops;

	atomic64_t rx_frames_ok;
	atomic64_t rx_status_ok;
	atomic64_t err_checksum;
	atomic64_t err_dlc_or_id;
	atomic64_t err_format;
	atomic64_t err_short_or_prefix;
	atomic64_t err_too_long;
	atomic64_t err_uart_flag;
	atomic64_t watchdog_trips;
	atomic64_t esp32_dropped_frames;
};

/* ---------------- Black box: the last 256 frames, kept until rmmod ---------------- */

struct cartap_bb_entry {
	struct timespec64 ts;
	canid_t can_id;
	u8 len;
	u8 data[8];
};

static DEFINE_SPINLOCK(cartap_bb_lock);
static struct cartap_bb_entry cartap_bb_ring[CARTAP_BB_SIZE];
static unsigned int cartap_bb_head;  /* next slot to write */
static unsigned int cartap_bb_count; /* filled slots, at most CARTAP_BB_SIZE */

static struct proc_dir_entry *cartap_proc_dir;

static void cartap_bb_record(canid_t can_id, u8 len, const u8 data[8])
{
	struct cartap_bb_entry *slot;
	unsigned long flags;

	spin_lock_irqsave(&cartap_bb_lock, flags);
	slot = &cartap_bb_ring[cartap_bb_head];
	ktime_get_real_ts64(&slot->ts);
	slot->can_id = can_id;
	slot->len = len;
	memcpy(slot->data, data, 8);
	/* When full, the next write overwrites the oldest frame. */
	cartap_bb_head = (cartap_bb_head + 1) % CARTAP_BB_SIZE;
	if (cartap_bb_count < CARTAP_BB_SIZE)
		cartap_bb_count++;
	spin_unlock_irqrestore(&cartap_bb_lock, flags);
}

/* cat /proc/cartap/blackbox: oldest frame first. */
static int cartap_bb_show(struct seq_file *m, void *v)
{
	unsigned long flags;
	unsigned int start;
	unsigned int i;

	(void)v;

	/* Hold the lock so no new frame changes the ring while it is printed. */
	spin_lock_irqsave(&cartap_bb_lock, flags);
	start = (cartap_bb_head + CARTAP_BB_SIZE - cartap_bb_count) % CARTAP_BB_SIZE;
	for (i = 0; i < cartap_bb_count; i++) {
		const struct cartap_bb_entry *e =
			&cartap_bb_ring[(start + i) % CARTAP_BB_SIZE];

		seq_printf(m, "%lld.%09ld %08X [%u] %02X %02X %02X %02X %02X %02X %02X %02X\n",
			   (long long)e->ts.tv_sec, e->ts.tv_nsec,
			   e->can_id, e->len,
			   e->data[0], e->data[1], e->data[2], e->data[3],
			   e->data[4], e->data[5], e->data[6], e->data[7]);
	}
	spin_unlock_irqrestore(&cartap_bb_lock, flags);
	return 0;
}

/* ---------------- ethtool -S can0: why lines were accepted or rejected ---------------- */

static const char cartap_stat_names[][ETH_GSTRING_LEN] = {
	"rx_frames_ok",
	"rx_status_ok",
	"err_checksum",
	"err_dlc_or_id",
	"err_format",
	"err_short_or_prefix",
	"err_too_long",
	"err_uart_flag",
	"watchdog_trips",
	"esp32_dropped_frames",
};

#define CARTAP_NUM_STATS ARRAY_SIZE(cartap_stat_names)

static int cartap_get_sset_count(struct net_device *dev, int sset)
{
	(void)dev;

	if (sset == ETH_SS_STATS)
		return (int)CARTAP_NUM_STATS;
	return -EOPNOTSUPP;
}

static void cartap_get_strings(struct net_device *dev, u32 stringset, u8 *data)
{
	size_t i;

	(void)dev;

	if (stringset != ETH_SS_STATS)
		return;

	memset(data, 0, CARTAP_NUM_STATS * ETH_GSTRING_LEN);
	for (i = 0; i < CARTAP_NUM_STATS; i++)
		strscpy((char *)(data + i * ETH_GSTRING_LEN),
			cartap_stat_names[i], ETH_GSTRING_LEN);
}

static void cartap_get_ethtool_stats(struct net_device *dev,
				     struct ethtool_stats *stats, u64 *data)
{
	struct cartap *ct = netdev_priv(dev);

	(void)stats;

	data[0] = (u64)atomic64_read(&ct->rx_frames_ok);
	data[1] = (u64)atomic64_read(&ct->rx_status_ok);
	data[2] = (u64)atomic64_read(&ct->err_checksum);
	data[3] = (u64)atomic64_read(&ct->err_dlc_or_id);
	data[4] = (u64)atomic64_read(&ct->err_format);
	data[5] = (u64)atomic64_read(&ct->err_short_or_prefix);
	data[6] = (u64)atomic64_read(&ct->err_too_long);
	data[7] = (u64)atomic64_read(&ct->err_uart_flag);
	data[8] = (u64)atomic64_read(&ct->watchdog_trips);
	data[9] = (u64)atomic64_read(&ct->esp32_dropped_frames);
}

static const struct ethtool_ops cartap_ethtool_ops = {
	.get_sset_count = cartap_get_sset_count,
	.get_strings = cartap_get_strings,
	.get_ethtool_stats = cartap_get_ethtool_stats,
	.get_ts_info = ethtool_op_get_ts_info,
};

/* ---------------- Handing frames to Linux ---------------- */

/*
 * Give one CAN frame (data or error) to Linux, which copies it to every open
 * CAN socket on can0. skb is NULL if the allocation failed.
 */
static void cartap_deliver(struct cartap *ct, struct sk_buff *skb,
			   const struct can_frame *cf)
{
	struct net_device *dev = ct->dev;

	if (!skb) {
		dev->stats.rx_dropped++;
		return;
	}
	dev->stats.rx_packets++;
	dev->stats.rx_bytes += cf->len;
	if (!READ_ONCE(ct->closing) && netif_running(dev))
		netif_rx(skb);
	else
		kfree_skb(skb);
}

/* Silence watchdog: runs when no valid line arrived for watchdog_ms. */
static void cartap_watchdog_cb(struct timer_list *t)
{
	struct cartap *ct = timer_container_of(ct, t, wd_timer);
	struct net_device *dev = ct->dev;
	struct can_frame *cf = NULL;
	struct sk_buff *skb;
	unsigned long flags;
	bool active;

	spin_lock_irqsave(&ct->lock, flags);
	active = !READ_ONCE(ct->closing) && ct->running && netif_running(dev);
	if (active)
		ct->carrier_lost = true;
	spin_unlock_irqrestore(&ct->lock, flags);

	if (!active)
		return;

	netif_carrier_off(dev);
	atomic64_inc(&ct->watchdog_trips);
	netdev_warn(dev, "silence watchdog expired (%u ms)\n",
		    READ_ONCE(watchdog_ms));

	skb = alloc_can_err_skb(dev, &cf);
	if (skb) {
		cf->can_id |= CAN_ERR_CRTL;
		cf->data[1] = CAN_ERR_CRTL_UNSPEC;
	}
	cartap_deliver(ct, skb, cf);
}

/*
 * A valid line proves the device is alive: turn the carrier back on if the
 * watchdog had turned it off, and restart the watchdog countdown.
 * Returns false while can0 is down or closing (the line is then ignored).
 */
static bool cartap_line_alive(struct cartap *ct)
{
	struct net_device *dev = ct->dev;
	bool restore_carrier = false;
	unsigned long flags;
	unsigned int wd;
	bool up;

	spin_lock_irqsave(&ct->lock, flags);
	up = !READ_ONCE(ct->closing) && ct->running && netif_running(dev);
	if (up) {
		restore_carrier = ct->carrier_lost;
		ct->carrier_lost = false;
		wd = READ_ONCE(watchdog_ms);
		if (wd > 0)
			mod_timer(&ct->wd_timer, jiffies + msecs_to_jiffies(wd));
	}
	spin_unlock_irqrestore(&ct->lock, flags);

	if (restore_carrier)
		netif_carrier_on(dev);
	return up;
}

/* ---------------- can0 network interface ---------------- */

static int cartap_net_open(struct net_device *dev)
{
	struct cartap *ct = netdev_priv(dev);
	unsigned long flags;
	int err;

	err = open_candev(dev);
	if (err)
		return err;

	ct->can.state = CAN_STATE_ERROR_ACTIVE;

	spin_lock_irqsave(&ct->lock, flags);
	ct->running = true;
	ct->carrier_lost = false;
	spin_unlock_irqrestore(&ct->lock, flags);

	netif_carrier_on(dev);
	netif_start_queue(dev);

	return 0;
}

static int cartap_net_stop(struct net_device *dev)
{
	struct cartap *ct = netdev_priv(dev);
	unsigned long flags;

	spin_lock_irqsave(&ct->lock, flags);
	ct->running = false;
	spin_unlock_irqrestore(&ct->lock, flags);

	timer_delete_sync(&ct->wd_timer);
	netif_stop_queue(dev);
	close_candev(dev);
	ct->can.state = CAN_STATE_STOPPED;

	return 0;
}

/* Listen-only: anything a program tries to send is dropped, never transmitted. */
static netdev_tx_t cartap_start_xmit(struct sk_buff *skb, struct net_device *dev)
{
	if (can_dev_dropped_skb(dev, skb))
		return NETDEV_TX_OK;

	kfree_skb(skb);
	dev->stats.tx_dropped++;
	return NETDEV_TX_OK;
}

static const struct net_device_ops cartap_netdev_ops = {
	.ndo_open = cartap_net_open,
	.ndo_stop = cartap_net_stop,
	.ndo_start_xmit = cartap_start_xmit,
};

/* ---------------- One complete line ---------------- */

/* Status-line digit 0..3 -> Linux CAN state. */
static enum can_state cartap_map_state(u8 state_digit)
{
	switch (state_digit) {
	case 0:
		return CAN_STATE_ERROR_ACTIVE;
	case 1:
		return CAN_STATE_ERROR_WARNING;
	case 2:
		return CAN_STATE_ERROR_PASSIVE;
	default:
		return CAN_STATE_BUS_OFF;
	}
}

/* $F / $E line: one CAN data frame for every reader of can0. */
static void cartap_handle_frame(struct cartap *ct, const struct cartap_parsed_line *p)
{
	struct can_frame *cf = NULL;
	struct sk_buff *skb;
	canid_t can_id = (canid_t)p->id;

	atomic64_inc(&ct->rx_frames_ok);
	if (!cartap_line_alive(ct))
		return;

	if (p->type == 'E')
		can_id |= CAN_EFF_FLAG;

	cartap_bb_record(can_id, p->dlc, p->data);

	skb = alloc_can_skb(ct->dev, &cf);
	if (skb) {
		cf->can_id = can_id;
		cf->len = p->dlc;
		memcpy(cf->data, p->data, 8);
	}
	cartap_deliver(ct, skb, cf);
}

/* $S line: ESP32 health. The ID field is a drop total, the DLC digit a state. */
static void cartap_handle_status(struct cartap *ct, const struct cartap_parsed_line *p)
{
	enum can_state new_state = cartap_map_state(p->dlc);
	struct net_device *dev = ct->dev;
	struct can_frame *cf = NULL;
	struct sk_buff *skb;
	u32 drop_delta = 0;

	atomic64_inc(&ct->rx_status_ok);

	/* The ESP32 sends a running total, so only the increase is new. */
	if (p->id > ct->last_esp32_drops)
		drop_delta = p->id - ct->last_esp32_drops;
	ct->last_esp32_drops = p->id;

	if (!cartap_line_alive(ct))
		return;

	/* State changed: update can0's state and tell readers with an error frame. */
	if (new_state != ct->can.state) {
		skb = alloc_can_err_skb(dev, &cf);
		can_change_state(dev, cf, new_state, new_state);
		cartap_deliver(ct, skb, cf);
	}

	/* Frames the ESP32 had to drop: count them and send an RX-overflow error frame. */
	if (drop_delta > 0) {
		dev->stats.rx_missed_errors += drop_delta;
		atomic64_add(drop_delta, &ct->esp32_dropped_frames);
		skb = alloc_can_err_skb(dev, &cf);
		if (skb) {
			cf->can_id |= CAN_ERR_CRTL;
			cf->data[1] = CAN_ERR_CRTL_RX_OVERFLOW;
		}
		cartap_deliver(ct, skb, cf);
	}
}

static void cartap_handle_line(struct cartap *ct, const char *line, size_t len)
{
	struct cartap_parsed_line parsed;
	atomic64_t *reject_counter;

	switch (cartap_parse_line(line, len, &parsed)) {
	case CARTAP_OK_FRAME:
		cartap_handle_frame(ct, &parsed);
		return;
	case CARTAP_OK_STATUS:
		cartap_handle_status(ct, &parsed);
		return;
	case CARTAP_ERR_FORMAT:
		reject_counter = &ct->err_format;
		break;
	case CARTAP_ERR_CHECKSUM:
		reject_counter = &ct->err_checksum;
		break;
	case CARTAP_ERR_DLC_OR_ID:
		reject_counter = &ct->err_dlc_or_id;
		break;
	case CARTAP_ERR_TOO_LONG:
		reject_counter = &ct->err_too_long;
		break;
	case CARTAP_ERR_SHORT_OR_PREFIX:
	default:
		reject_counter = &ct->err_short_or_prefix;
		break;
	}
	/* Rejected line: one reason counter plus the standard rx_errors total. */
	atomic64_inc(reject_counter);
	ct->dev->stats.rx_errors++;
}

/* ---------------- Line discipline: the bytes from the serial port ---------------- */

/* ldattach selected discipline 29 for a port: create can0 for it. */
static int cartap_ldisc_open(struct tty_struct *tty)
{
	struct net_device *dev;
	struct cartap *ct;
	int err;

	dev = alloc_candev(sizeof(*ct), 0);
	if (!dev)
		return -ENOMEM;

	ct = netdev_priv(dev);
	ct->dev = dev;
	spin_lock_init(&ct->lock);
	ct->closing = false;
	ct->running = false;
	ct->carrier_lost = false;
	ct->line_len = 0;
	ct->line_overrun = false;
	ct->last_esp32_drops = 0;

	ct->can.bittiming.bitrate = 500000;
	ct->can.state = CAN_STATE_STOPPED;
	err = can_set_static_ctrlmode(dev, CAN_CTRLMODE_LISTENONLY);
	if (err)
		goto free_dev;

	dev->netdev_ops = &cartap_netdev_ops;
	dev->ethtool_ops = &cartap_ethtool_ops;

	timer_setup(&ct->wd_timer, cartap_watchdog_cb, 0);

	tty->disc_data = ct;
	tty->receive_room = 65536;

	err = register_candev(dev);
	if (!err)
		return 0;

	tty->disc_data = NULL;
free_dev:
	free_candev(dev);
	return err;
}

/* The port was detached or unplugged: stop the timer, then remove can0. */
static void cartap_ldisc_close(struct tty_struct *tty)
{
	struct cartap *ct = tty->disc_data;
	unsigned long flags;

	if (!ct)
		return;

	spin_lock_irqsave(&ct->lock, flags);
	WRITE_ONCE(ct->closing, true);
	ct->running = false;
	spin_unlock_irqrestore(&ct->lock, flags);

	timer_delete_sync(&ct->wd_timer); /* must finish before the memory is freed */
	unregister_candev(ct->dev);
	tty->disc_data = NULL;
	free_candev(ct->dev);
}

/* The serial port went away (USB unplug): stop accepting data at once. */
static void cartap_ldisc_hangup(struct tty_struct *tty)
{
	struct cartap *ct = tty->disc_data;
	unsigned long flags;

	if (!ct)
		return;

	spin_lock_irqsave(&ct->lock, flags);
	WRITE_ONCE(ct->closing, true);
	ct->line_len = 0;
	ct->line_overrun = false;
	spin_unlock_irqrestore(&ct->lock, flags);

	netif_carrier_off(ct->dev);
	netif_device_detach(ct->dev);
}

/*
 * Bytes arrived from the serial port, in chunks of any size. Collect them
 * until '\n', then check the complete line. fp marks bytes the UART
 * received with a framing or parity error.
 */
static void cartap_ldisc_receive_buf(struct tty_struct *tty, const u8 *cp,
				     const u8 *fp, size_t count)
{
	struct cartap *ct = tty->disc_data;
	size_t i;

	if (!ct || READ_ONCE(ct->closing))
		return;

	for (i = 0; i < count; i++) {
		u8 ch;

		if (READ_ONCE(ct->closing))
			return;

		if (fp && fp[i] != TTY_NORMAL) {
			atomic64_inc(&ct->err_uart_flag);
			ct->dev->stats.rx_errors++;
			ct->line_len = 0;
			ct->line_overrun = false;
			continue;
		}

		ch = cp[i];
		if (ch == '\n') {
			if (ct->line_overrun) {
				atomic64_inc(&ct->err_too_long);
				ct->dev->stats.rx_errors++;
				ct->line_len = 0;
				ct->line_overrun = false;
			} else {
				size_t len = ct->line_len;

				ct->line_len = 0;
				cartap_handle_line(ct, ct->line_buf, len);
			}
			continue;
		}

		/* Too long: drop everything up to the next '\n'. */
		if (ct->line_overrun)
			continue;

		if (ct->line_len < CARTAP_LINE_PAYLOAD_LEN)
			ct->line_buf[ct->line_len++] = (char)ch;
		else
			ct->line_overrun = true;
	}
}

static struct tty_ldisc_ops cartap_ldisc = {
	.owner = THIS_MODULE,
	.num = N_DEVELOPMENT,
	.name = "cartap",
	.open = cartap_ldisc_open,
	.close = cartap_ldisc_close,
	.hangup = cartap_ldisc_hangup,
	.receive_buf = cartap_ldisc_receive_buf,
};

/* ---------------- Module load and unload ---------------- */

static int __init cartap_init(void)
{
	int err;

	cartap_proc_dir = proc_mkdir("cartap", NULL);
	if (!cartap_proc_dir)
		return -ENOMEM;

	if (!proc_create_single("blackbox", (umode_t)(blackbox_mode & 0777),
				cartap_proc_dir, cartap_bb_show)) {
		err = -ENOMEM;
		goto err_rm_proc;
	}

	err = tty_register_ldisc(&cartap_ldisc);
	if (err)
		goto err_rm_proc;

	pr_info("cartap: loaded (ldisc=%d, watchdog_ms=%u, blackbox=%u frames)\n",
		N_DEVELOPMENT, watchdog_ms, CARTAP_BB_SIZE);
	return 0;

err_rm_proc:
	proc_remove(cartap_proc_dir);
	return err;
}

static void __exit cartap_exit(void)
{
	tty_unregister_ldisc(&cartap_ldisc);
	proc_remove(cartap_proc_dir);
	pr_info("cartap: unloaded\n");
}

module_init(cartap_init);
module_exit(cartap_exit);

MODULE_LICENSE("GPL");
MODULE_AUTHOR("CarTap OS Project");
MODULE_DESCRIPTION("CarTap read-only SocketCAN line discipline driver");
MODULE_ALIAS_LDISC(N_DEVELOPMENT);
