/*
 * emucd.c - userspace daemon for Innodisk EGUC-F2S3 CAN interface driver
 *
 * Copyright (c) 2025 Innodisk Inc.
 *
 * This program is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation; either version 2 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program; if not, write to the Free Software
 * Foundation, Inc., 59 Temple Place, Suite 330, Boston, MA  02111-1307  USA
 *
 * Send feedback to <linux-can@vger.kernel.org>
 *
 */

#include <stdio.h>
#include <stdlib.h>
#include <stdbool.h>
#include <string.h>
#include <unistd.h>
#include <time.h>
#include <sys/types.h>
#include <sys/stat.h>
#include <sys/socket.h>
#include <fcntl.h>
#include <syslog.h>
#include <errno.h>
#include <pwd.h>
#include <signal.h>
#include <sys/ioctl.h>
#include <net/if.h>
#include <termios.h>
#include <linux/tty.h>
#include <linux/sockios.h>
#include <linux/version.h>

#include "version.h"
#include "ini.h"
#include "lib_emuc_2.h"

#define  RS232_PORTNR   68
#define  FILE_PATH_MAX  1024
#define  CANFD_MODEL_1  "02FD"   // dual CANFD
#define  CANFD_MODEL_2  "04FD"   // quad CANFD

typedef struct
{
  char   model[VER_LEN];
  char   can_name[2][IFNAMSIZ+1];

} MODEL_INFO;
typedef struct
{
  CUSTOMIZED_CONFIG time_cfg[2];

} INI_ITEM;

typedef struct
{
  int   normalrate_1;
  int   normalrate_2;
  int   datarate_1;
  int   datarate_2;
  int   FD_en_1;
  int   FD_en_2;
  int   errorType;
  char  *set_timing_cfg;
  int   run_as_daemon;
  int   time_out_int;

} ARG_INFO;

extern char *comports [RS232_PORTNR];

/*====================================================================================*/
#define HIGH_LEVEL_PROTOCAL 0

#define INNO_XMIT_DELAY_CMD 0x14A9 /* in decimal: 5289+0 */
#define INNO_XMIT_MODEL_CMD 0x14AA /* in decimal: 5289+1 */
#define INNO_SET_MTU_CMD    0x14AB /* in decimal: 5289+2 */

/*
 * Ldisc number for emuc.
 * Beform 3.1.0, the ldisc number is private define
 * in kernel, usrspace application cannot use it.
 */
#if KERNEL_VERSION_CODE >= KERNEL_VERSION(5,18,0)
  #define N_EMUC (N_DEVELOPMENT)
#elif KERNEL_VERSION_CODE >= KERNEL_VERSION(3,1,0)
  #define N_EMUC (NR_LDISCS - 1)
#endif

#define   DAEMON_NAME       "emucd"
#define   TTYPATH_LENGTH    64
#define   CUSTOM_OPT_0      0
#define   CUSTOM_OPT_1      1

static int  emucd_running;
static int  exit_code;
static char ttypath [TTYPATH_LENGTH];

static void        reset_2_default              (int com_port);
static void        print_version                (char *prg);
static void        print_usage                  (char *prg);
static void        child_handler                (int signum);
static int         look_up_emuc_comport         (const char *tty);
static int         check_can_normalrate_format  (const char *normalrate);
static int         check_can_datarate_format    (const char * datarate);
static int         check_can_error_type         (const char *errorTypeStr);
static int         check_can_FD_en_format       (const char * FD_en);
static const char *look_up_can_normalrate       (int normalrate);
static const char *look_up_can_datarate         (int datarate);
static const char *look_up_can_error_type       (int errorType);
static char       *look_up_xmit_delay_b2s3      (int normalrate);
static void        get_ini_path                 (char *dest_rtn, char *ini_name);
static int         handler_ini                  (void *user, const char *section, const char *name, const char *value);

/* global variable (for end process) */
int             port;
int             ldisc;
int             fd = -1;
speed_t         old_ispeed;
speed_t         old_ospeed;
struct termios  tios;

static ARG_INFO arg_info =
                {
                  .normalrate_1   = -1,
                  .normalrate_2   = -1,
                  .datarate_1     = -1,
                  .datarate_2     = -1,
                  .FD_en_1        = 0,
                  .FD_en_2        = 0,
                  .errorType      = 0,
                  .set_timing_cfg = NULL,
                  .run_as_daemon  = 1,
                  .time_out_int   = 0
                };

/*------------------------------------------------------------------------------------*/
int main (int argc, char *argv[])
{
  int             opt;
  int             channel;
  int             open_com_rtn = 1;
  char           *pch;
  char           *tty = NULL;
  char           *name[2];
  char            buf[IFNAMSIZ + 1];
  char const     *devprefix = "/dev/";
  clock_t         start;
  clock_t         time_out;
  VER_INFO        ver_info;
  MODEL_INFO      model_info;
  /* CANFD */
  CFG_CANFD       cfg_canfd = {0};
  INI_ITEM        ini_item = {0};


#ifdef N_EMUC
  ldisc = N_EMUC;
#else
  ldisc = 17; /* N_SLCAN */
#endif

  name[0] = NULL;
  name[1] = NULL;
  ttypath[0] = '\0';

  while ((opt = getopt(argc, argv, "s:d:e:f:T:Fvt:h")) != -1)
  {
    switch (opt)
    {
      case 's':
                if (check_can_normalrate_format(optarg) < 0)
                  print_usage(argv[0]);
                break;
      case 'd': /* DataRate */
                if (check_can_datarate_format(optarg) < 0)
                  print_usage(argv[0]);
                break;
      case 'e':
                if (check_can_error_type(optarg) < 0)
                  print_usage(argv[0]);
                break;
      case 'f': /* enable CAN FD */
                if (check_can_FD_en_format(optarg) < 0)
                  print_usage(argv[0]);
                break;
      case 'T':
                arg_info.set_timing_cfg = optarg;
                break;
      case 'F':
                arg_info.run_as_daemon = 0;
                break;
      case 't':
                arg_info.time_out_int = atoi(optarg);
                break;
      case 'v':
                if(argc == 3)
                {
                  print_version(argv[2]); /* print_version function will exit the program */
                }
      case 'h':
      default:
                print_usage(argv[0]);
                break;
    }
  }

  /* Check normalrate and datarate combination is verified or not */
  if(arg_info.FD_en_1)
  {
    if(arg_info.datarate_1 == 2)
    {
      if(arg_info.normalrate_1 < 4)
        print_usage(argv[0]);
    }
    else
    {
      if(arg_info.normalrate_1 < 6)
        print_usage(argv[0]);
    }
  }

  if(arg_info.FD_en_2)
  {
    if(arg_info.datarate_2 == 2)
    {
      if(arg_info.normalrate_2 < 4)
        print_usage(argv[0]);
    }
    else
    {
      if(arg_info.normalrate_2 < 6)
        print_usage(argv[0]);
    }
  }

  /* Initialize the logging interface */
  if(arg_info.run_as_daemon)
    openlog(DAEMON_NAME, LOG_PID, LOG_LOCAL5);

  /* Parse serial device name and optional can interface name */
  tty = argv[optind];
  if (NULL == tty)
    print_usage(argv[0]);

  name[0] = argv[optind + 1];
  if (name[0])
    name[1] = argv[optind + 2];

  /* Prepare the tty device name string */
  pch = strstr(tty, devprefix);
  if (pch != tty)
    snprintf(ttypath, TTYPATH_LENGTH, "%s%s", devprefix, tty);
  else
    snprintf(ttypath, TTYPATH_LENGTH, "%s", tty);

  if(arg_info.run_as_daemon) syslog(LOG_INFO, "starting on TTY device %s", ttypath);
  else                       printf("starting on TTY device %s\n", ttypath);

  /* Set can normalrate by EMUC library */
  if((arg_info.normalrate_1 != -1) && (arg_info.normalrate_2 != -1))
  {
    port = look_up_emuc_comport(ttypath);
    
    if(port < 0)
    {
      if(arg_info.run_as_daemon) syslog(LOG_ERR, "unknown comport");
      else                       printf("unknown comport\n");
      exit(EXIT_FAILURE);
    }

    /* Check if timeout is needed */
    if(0 == arg_info.time_out_int)
    {
      open_com_rtn = EMUCOpenSocketCAN(port, &fd);
    }
    else
    {
      time_out = (clock_t) arg_info.time_out_int;
      time_out = time_out * 1000 * 1000; /* [sec] */
      start = clock();

      if(arg_info.run_as_daemon) syslog(LOG_INFO, "set open comport timeout: %d [sec]", arg_info.time_out_int);
      else                       printf("set open comport timeout: %d [sec]\n", arg_info.time_out_int);

      while(1)
      {
        open_com_rtn = EMUCOpenSocketCAN(port, &fd);

        if(clock() > (start + time_out))
        {
          if(arg_info.run_as_daemon) syslog(LOG_ERR, "open comport timeout: %s, %d", ttypath, port);
          else                       printf("open comport timeout: %s, %d\n", ttypath, port);
          exit(EXIT_FAILURE);
        }
        else if(0 == open_com_rtn)
          break;
      }
    }

    /* open COM port successfully */
    if(0 == open_com_rtn)
    {
#if 1
      /* inactive device without check return code */
      EMUCInitCAN(port, EMUC_INACTIVE, EMUC_INACTIVE);
#else
      if(EMUCInitCAN(port, EMUC_INACTIVE, EMUC_INACTIVE))
      {
        if(arg_info.run_as_daemon) syslog(LOG_ERR, "EMUCInitCAN() failed!");
        else                       printf("EMUCInitCAN() failed!\n");
        exit(EXIT_FAILURE);
      }
#endif

      EMUCShowVer(port, &ver_info);

      if(arg_info.run_as_daemon) syslog(LOG_INFO, "open comport successfully: %s, %d", ttypath, port);
      else                       printf("open comport successfully: %s, %d\n", ttypath, port);
      reset_2_default(port);

      /* set normal rate */
      if((arg_info.normalrate_1 != -1) && (arg_info.normalrate_2 == -1))
      {
        if(0 == EMUCSetBaudRate(port, arg_info.normalrate_1, arg_info.normalrate_2))
        {
          if(arg_info.run_as_daemon)
          {
            syslog(LOG_INFO, "Set can normalrate to %s on channel 1", look_up_can_normalrate(arg_info.normalrate_1));
            syslog(LOG_INFO, "Set can normalrate to %s on channel 2", look_up_can_normalrate(arg_info.normalrate_2));
          }
          else
          {
            printf("Set can normalrate to %s on channel 1\n", look_up_can_normalrate(arg_info.normalrate_1));
            printf("Set can normalrate to %s on channel 2\n", look_up_can_normalrate(arg_info.normalrate_2));
          }
        }
        else
        {
          if(arg_info.run_as_daemon) syslog(LOG_ERR, "EMUCSetBaudRate() failed!");
          else                       printf("EMUCSetBaudRate() failed!\n");
          exit(EXIT_FAILURE);
        }
      }

      /* CANFD */
      if(strcmp(ver_info.model, CANFD_MODEL_1) == 0 || strcmp(ver_info.model, CANFD_MODEL_2) == 0)
      {
        /* set timing config */
        if(arg_info.set_timing_cfg) // check set_timing_cfg not NULL
        {
          if(strlen(arg_info.set_timing_cfg) == 1)
          {
            /* load ini */
            char *cfg_file0 = "time_cfg0.ini";
            char *cfg_file1 = "time_cfg1.ini";
            char path0[FILE_PATH_MAX] = {0};
            char path1[FILE_PATH_MAX] = {0};
            get_ini_path(path0, cfg_file0);
            get_ini_path(path1, cfg_file1);
            CANFD_TIMING_CONFIG_T config = {0};
            /* cfg0 */
            if (ini_parse(path0, handler_ini, &config) < 0) {
                printf("Can't load '%s'\n", cfg_file0);
                return 1;
            }
            memcpy(&ini_item.time_cfg[CUSTOM_OPT_0].sConfigBitTiming, &config, sizeof(CANFD_TIMING_CONFIG_T));
            ini_item.time_cfg[CUSTOM_OPT_0].Customized_OPT_INDEX = CUSTOM_OPT_0;

            memset(&config, 0, sizeof(CANFD_TIMING_CONFIG_T));
            /* cfg1 */
            if (ini_parse(path1, handler_ini, &config) < 0) {
                printf("Can't load '%s'\n", cfg_file1);
                return 1;
            }
            memcpy(&ini_item.time_cfg[CUSTOM_OPT_1].sConfigBitTiming, &config, sizeof(CANFD_TIMING_CONFIG_T));
            ini_item.time_cfg[CUSTOM_OPT_1].Customized_OPT_INDEX = CUSTOM_OPT_1;

            /* write timing cfg */
            int time_cfg_case = (int) strtol(arg_info.set_timing_cfg, NULL, 16);
            if(time_cfg_case < 3)
            {
              if(time_cfg_case == 0)
              {
                if(EMUCSet_TimingCFG_CANFD(port, &ini_item.time_cfg[CUSTOM_OPT_0]) == 0)
                {
                  if(arg_info.run_as_daemon) syslog(LOG_INFO, "Set Timing config to CUSTOM_OPT_%d", CUSTOM_OPT_0);
                  else                       printf("Set Timing config to CUSTOM_OPT_%d\n", CUSTOM_OPT_0);
                }
                else
                {
                  if(arg_info.run_as_daemon) syslog(LOG_ERR, "EMUCSet_TimingCFG_CANFD() failed!");
                  else                       printf("EMUCSet_TimingCFG_CANFD() failed!\n");
                  exit(EXIT_FAILURE);
                }
              }
              else if(time_cfg_case == 1)
              {
                if(EMUCSet_TimingCFG_CANFD(port, &ini_item.time_cfg[CUSTOM_OPT_1]) == 0)
                {
                  if(arg_info.run_as_daemon) syslog(LOG_INFO, "Set Timing config to CUSTOM_OPT_%d", CUSTOM_OPT_1);
                  else                       printf("Set Timing config to CUSTOM_OPT_%d\n", CUSTOM_OPT_1);
                }
                else
                {
                  if(arg_info.run_as_daemon) syslog(LOG_ERR, "EMUCSet_TimingCFG_CANFD() failed!");
                  else                       printf("EMUCSet_TimingCFG_CANFD() failed!\n");
                  exit(EXIT_FAILURE);
                }
                
              }
              else
              {
                if(EMUCSet_TimingCFG_CANFD(port, &ini_item.time_cfg[CUSTOM_OPT_0]) == 0)
                {
                  if(arg_info.run_as_daemon) syslog(LOG_INFO, "Set Timing config to CUSTOM_OPT_%d", CUSTOM_OPT_0);
                  else                       printf("Set Timing config to CUSTOM_OPT_%d\n", CUSTOM_OPT_0);
                }
                else
                {
                  if(arg_info.run_as_daemon) syslog(LOG_ERR, "EMUCSet_TimingCFG_CANFD() failed!");
                  else                       printf("EMUCSet_TimingCFG_CANFD() failed!\n");
                  exit(EXIT_FAILURE);
                }

                if(EMUCSet_TimingCFG_CANFD(port, &ini_item.time_cfg[CUSTOM_OPT_1]) == 0)
                {
                  if(arg_info.run_as_daemon) syslog(LOG_INFO, "Set Timing config to CUSTOM_OPT_%d", CUSTOM_OPT_1);
                  else                       printf("Set Timing config to CUSTOM_OPT_%d\n", CUSTOM_OPT_1);
                }
                else
                {
                  if(arg_info.run_as_daemon) syslog(LOG_ERR, "EMUCSet_TimingCFG_CANFD() failed!");
                  else                       printf("EMUCSet_TimingCFG_CANFD() failed!\n");
                  exit(EXIT_FAILURE);
                }
              }
            }

            
          }

        }
        

        /* enable CAN FD */
        cfg_canfd.CAN1_FDF_EN = arg_info.FD_en_1;
        cfg_canfd.CAN2_FDF_EN = arg_info.FD_en_2;

        /* set data rate */
        if((arg_info.datarate_1 != -1) && (arg_info.datarate_2 != -1))
        {
          cfg_canfd.CAN1_DataRate = (unsigned char) arg_info.datarate_1;
          cfg_canfd.CAN2_DataRate = (unsigned char) arg_info.datarate_2;
          if(0 == EMUCSetCFG_CANFD(port, &cfg_canfd))
          {
            if(arg_info.run_as_daemon)
            {
              syslog(LOG_INFO, "Set can datarate to %s on channel 1", look_up_can_datarate(arg_info.datarate_1));
              syslog(LOG_INFO, "Set can datarate to %s on channel 2", look_up_can_datarate(arg_info.datarate_2));
            }
            else
            {
              printf("Set can datarate to %s on channel 1\n", look_up_can_datarate(arg_info.datarate_1));
              printf("Set can datarate to %s on channel 2\n", look_up_can_datarate(arg_info.datarate_2));
            }
          }
          else
          {
            if(arg_info.run_as_daemon) syslog(LOG_ERR, "EMUCSetCFG_CANFD() failed!");
            else              printf("EMUCSetCFG_CANFD() failed!\n");
            exit(EXIT_FAILURE);
          }
        }

      }
      else
      {
        printf("This device unsupport CANFD!!!\n");
      }

      if(0 == EMUCSetErrorType(port, arg_info.errorType))
      {
        if(arg_info.run_as_daemon) syslog(LOG_INFO, "set can error type to %s on both channel", look_up_can_error_type(arg_info.errorType));
        else                       printf("set can error type to %s on both channel\n", look_up_can_error_type(arg_info.errorType));
      }
      else
      {
        if(arg_info.run_as_daemon) syslog(LOG_ERR, "EMUCSetErrorType() failed!");
        else                       printf("EMUCSetErrorType() failed!\n");
        exit(EXIT_FAILURE);
      }

#if 0 /* emuc active from driver (module version: v2.5) */
      if(EMUCInitCAN(port, EMUC_ACTIVE, EMUC_ACTIVE))
      {
        if(arg_info.run_as_daemon) syslog(LOG_ERR, "EMUCInitCAN() failed!");
        else                       printf("EMUCInitCAN() failed!\n");
        exit(EXIT_FAILURE);
      }
#endif
    }
    else
    {
      if(arg_info.run_as_daemon) syslog(LOG_ERR, "fail to open comport: %s, %d", ttypath, port);
      else                       printf("fail to open comport: %s, %d\n", ttypath, port);
      exit(EXIT_FAILURE);
    }
  }

  /* Daemonize */
  if (arg_info.run_as_daemon)
  {
    if (daemon(0, 0))
    {
      printf("failed to daemonize!\n");
      exit(EXIT_FAILURE);
    }
  }

  /* Trap signals that we expect to receive */
  /* End process */
  signal(SIGINT, child_handler);
  signal(SIGTERM, child_handler);

  emucd_running = 1;

  /* Now we are a daemon -- do the work for which we were paid */
  if (fd < 0)
  {
    if(arg_info.run_as_daemon) syslog(LOG_NOTICE, "failed to open TTY device %s\n", ttypath);
    else                       printf("failed to open TTY device %s\n", ttypath);
    perror(ttypath);
    exit(EXIT_FAILURE);
  }

  /* Configure baud rate */
  memset(&tios, 0, sizeof(struct termios));
  if (tcgetattr(fd, &tios) < 0)
  {
    if(arg_info.run_as_daemon) syslog(LOG_NOTICE, "failed to get attributes for TTY device %s: %s\n", ttypath, strerror(errno));
    else                       printf("failed to get attributes for TTY device %s: %s\n", ttypath, strerror(errno));
    exit(EXIT_FAILURE);
  }

  /* Get old values for later restore */
  old_ispeed = cfgetispeed(&tios);
  old_ospeed = cfgetospeed(&tios);

  /* Reset UART settings */
  cfmakeraw(&tios);
  tios.c_iflag &= ~IXOFF;
  tios.c_cflag &= ~CRTSCTS;

  /* Baud Rate */
  cfsetispeed(&tios, B9600);
  cfsetospeed(&tios, B9600);

  /* apply changes */
  if (tcsetattr(fd, TCSADRAIN, &tios) < 0)
  {
    if(arg_info.run_as_daemon) syslog(LOG_NOTICE, "Cannot set attributes for device \"%s\": %s!\n", ttypath, strerror(errno));
    else                       printf("Cannot set attributes for device \"%s\": %s!\n", ttypath, strerror(errno));
  }

  /* set slcan like discipline on given tty */
  if (ioctl(fd, TIOCSETD, &ldisc) < 0)
  {
    perror("ioctl TIOCSETD");
    exit(EXIT_FAILURE);
  }

  /* set xmit delay - INNO_XMIT_DELAY_CMD */
  if((ver_info.fw[1] == '4') || (ver_info.fw[1] == '5'))  // F2S3 F4S3 (nuvoton); 4=2port CANFD; 5=4port CANFD
  {
    if(ioctl(fd, INNO_XMIT_DELAY_CMD, look_up_xmit_delay_b2s3(arg_info.normalrate_1)) < 0)
    {
      perror("ioctl INNO_XMIT_DELAY_CMD");
      exit(EXIT_FAILURE);
    }
  }

  for (channel = 0; channel < 2; channel++)
  {
    /* retrieve the name of the created CAN netdevice */
    if (ioctl(fd, SIOCGIFNAME, buf) < 0)
    {
      perror("ioctl SIOCGIFNAME");
      exit(EXIT_FAILURE);
    }

    if(arg_info.run_as_daemon) syslog(LOG_NOTICE, "attached TTY %s channel %d to netdevice %s\n", ttypath, channel, buf);
    else                       printf("attached TTY %s channel %d to netdevice %s\n", ttypath, channel, buf);

    /* try to rename the created netdevice */
    if (name[channel])
    {
      struct ifreq ifr;
      int s = socket(PF_INET, SOCK_DGRAM, 0);

      if (s < 0)
      {
        perror("socket for interface rename");
        exit(EXIT_FAILURE);
      }
      else
      {
        strncpy(ifr.ifr_name, buf, IFNAMSIZ);
        strncpy(ifr.ifr_newname, name[channel], IFNAMSIZ);

        if (ioctl(s, SIOCSIFNAME, &ifr) < 0)
        {
          if(arg_info.run_as_daemon) syslog(LOG_NOTICE, "netdevice %s rename to %s failed\n", buf, name[channel]);
          else                       printf("netdevice %s rename to %s failed\n", buf, name[channel]);
          perror("ioctl SIOCSIFNAME rename");
          exit(EXIT_FAILURE);
        }
        else
        {
          if(arg_info.run_as_daemon) syslog(LOG_NOTICE, "netdevice %s renamed to %s\n", buf, name[channel]);
          else                       printf("netdevice %s renamed to %s\n", buf, name[channel]);
        }
        close(s);
      }
      strncpy(model_info.can_name[channel], name[channel], sizeof(name[channel]));
      model_info.can_name[channel][strlen(name[channel])] = '\0';
    }
    else
    {
      strncpy(model_info.can_name[channel], buf, sizeof(buf));
      model_info.can_name[channel][strlen(buf)] = '\0';
    }
  }

  if(arg_info.FD_en_1 || arg_info.FD_en_2)
  {
    /* set MTU CMD - INNO_SET_MTU_CMD */
    if(ioctl(fd, INNO_SET_MTU_CMD, &cfg_canfd) < 0)
    {
      perror("ioctl INNO_SET_MTU_CMD");
      exit(EXIT_FAILURE);
    }
  }

#if HIGH_LEVEL_PROTOCAL
  /* record model name - INNO_XMIT_MODEL_CMD */
  strncpy(model_info.model, ver_info.model, sizeof(ver_info.model));
  model_info.can_name[channel][strlen(ver_info.model)] = '\0';
  if(ioctl(fd, INNO_XMIT_MODEL_CMD, &model_info) < 0)
  {
    perror("ioctl INNO_XMIT_MODEL_CMD");
    exit(EXIT_FAILURE);
  }
#endif

  /* The Big Loop */
  if(arg_info.run_as_daemon) syslog(LOG_INFO, "EMUC-B2S3 SocketCAN utility ON");
  else                       printf("EMUC-B2S3 SocketCAN utility ON\n");
  while (emucd_running)
  {
    sleep(1);
  }


  /* end process: must kill by pkill -2 emucd */
  /*--------------------------------------------------------------*/
  /* Reset line discipline */
  if(arg_info.run_as_daemon) syslog(LOG_INFO, "stopping on TTY device %s", ttypath);
  else                       printf("stopping on TTY device %s\n", ttypath);
  ldisc = N_TTY;
  if (ioctl(fd, TIOCSETD, &ldisc) < 0)
  {
    perror("ioctl TIOCSETD");
    exit(EXIT_FAILURE);
  }

  /* Reset old rates */
  cfsetispeed(&tios, old_ispeed);
  cfsetospeed(&tios, old_ospeed);

  /* apply changes */
  if (tcsetattr(fd, TCSADRAIN, &tios) < 0)
  {
    if(arg_info.run_as_daemon) syslog(LOG_NOTICE, "Cannot set attributes for device \"%s\": %s!\n", ttypath, strerror(errno));
    else                       printf("Cannot set attributes for device \"%s\": %s!\n", ttypath, strerror(errno));
  }

  /* Finish up */
  if(arg_info.run_as_daemon) syslog(LOG_NOTICE, "terminated on %s", ttypath);
  else                       printf("terminated on %s\n", ttypath);

  if(arg_info.run_as_daemon)
    closelog();

  EMUCInitCAN(port, EMUC_INACTIVE, EMUC_INACTIVE);
  EMUCCloseDevice(port);

  return exit_code;
  /*--------------------------------------------------------------*/

} /* END: main() */




/*------------------------------------------------------------------------------------*/
static void reset_2_default (int com_port)
{
  EMUCInitCAN     (com_port, EMUC_INACTIVE, EMUC_INACTIVE);
  EMUCClearFilter (com_port, EMUC_CAN_1);
  EMUCClearFilter (com_port, EMUC_CAN_2);
  EMUCSetErrorType(com_port, EMUC_DIS_ALL);
  EMUCSetMode     (com_port, EMUC_NORMAL, EMUC_NORMAL);
}



/*------------------------------------------------------------------------------------*/
static void print_version (char *prg)
{
  int          com_port;
  char        *pch;
  char const  *devprefix = "/dev/";
  VER_INFO     ver_info;

  pch = strstr(prg, devprefix);
  if (pch != prg)
  {
    snprintf(ttypath, TTYPATH_LENGTH, "%s%s", devprefix, prg);
  }
  else
  {
    snprintf(ttypath, TTYPATH_LENGTH, "%s", prg);
  }

  com_port = look_up_emuc_comport(ttypath);

  if(com_port != -1)
  {
    /* utility version */
    fprintf(stdout, "Daemon utility version: %s\n", EMUC_DAEMON_UTILITY_VERSION);
    fprintf(stdout, "%s\n", "============================");

    /* api version */
    EMUCOpenSocketCAN(com_port, NULL);
    EMUCInitCAN(com_port, EMUC_INACTIVE, EMUC_INACTIVE);
    EMUCShowVer(com_port, &ver_info);
    fprintf(stdout, "FW ver: %s\n",  ver_info.fw);
    fprintf(stdout, "LIB ver: %s\n", ver_info.api);
    fprintf(stdout, "Model: %s\n",   ver_info.model);

  }

  exit(EXIT_SUCCESS);
}


/*------------------------------------------------------------------------------------*/
static void print_usage (char *prg)
{
  fprintf(stderr, "\nUsage: %s [options] <tty> [canif-name] [canif2-name]\n\n", prg);
  fprintf(stderr, "Options: -s <normalrate>[<normalrate>] (set CAN normalrate 0..7)\n");
  fprintf(stderr, "                0: 5    KBPS (support FW version >= 03.00)\n");
  fprintf(stderr, "                1: 10   KBPS (support FW version >= 03.00)\n");
  fprintf(stderr, "                2: 20   KBPS (support FW version >= 03.00)\n");
  fprintf(stderr, "                3: 50   KBPS (support FW version >= 03.00)\n");
  fprintf(stderr, "                4: 100  KBPS\n");
  fprintf(stderr, "                5: 125  KBPS\n");
  fprintf(stderr, "                6: 250  KBPS\n");
  fprintf(stderr, "                7: 500  KBPS\n");
  fprintf(stderr, "                8: 800  KBPS\n");
  fprintf(stderr, "                9: 1000 KBPS\n");
  fprintf(stderr, "                A: 400  KBPS\n");
  fprintf(stderr, "                B: CUSTOM_OPT_0\n");
  fprintf(stderr, "                C: CUSTOM_OPT_1\n");
  fprintf(stderr, "         -d <DataRate>[<DataRate>] (set DataRate 2...5)\n");
  fprintf(stderr, "                2: 2    MBPS (supports normalrate 100K and above)\n");
  fprintf(stderr, "                4: 4    MBPS (supports normalrate 250K and above)\n");
  fprintf(stderr, "                5: 5    MBPS (supports normalrate 250K and above)\n");
  fprintf(stderr, "         -e <errorType>[<errorType>] (set CANbus error type)\n");
  fprintf(stderr, "                0: EMUC_DIS_ALL\n");
  fprintf(stderr, "                1: EMUC_EE_ERR\n");
  fprintf(stderr, "                2: EMUC_BUS_ERR\n");
  fprintf(stderr, "                3: EMUC_EN_ALL\n");
  fprintf(stderr, "         -T <index>[<index>] (set custom timing configuration)\n");
  fprintf(stderr, "                0: set time_cfg0.ini to Customized_OPT_INDEX 0 \n");
  fprintf(stderr, "                1: set time_cfg1.ini to Customized_OPT_INDEX 1 \n");
  fprintf(stderr, "                2: set both cfg.ini to both Customized_OPT_INDEX \n");
  fprintf(stderr, "         -f <index>[<index>] (enable CAN FD)\n");
  fprintf(stderr, "                0: disable \n");
  fprintf(stderr, "                1: enable \n");
  fprintf(stderr, "         -F         (stay in foreground; no daemonize)\n");
  fprintf(stderr, "         -h         (show this help page)\n");
  fprintf(stderr, "         -v         (show version info)\n");
  fprintf(stderr, "         -t         (set open tty device timeout [sec])\n");
  fprintf(stderr, "\nExamples:\n");
  fprintf(stderr, "emucd_64 -v /dev/ttyACM0\n");
  fprintf(stderr, "emucd_64 -s7 /dev/ttyACM0\n");
  fprintf(stderr, "emucd_64 -s7 -e3 /dev/ttyACM0\n");
  fprintf(stderr, "emucd_64 -s79 /dev/ttyACM0 can0 can1\n");
  fprintf(stderr, "emucd_64 -s79 -t10 /dev/ttyACM0 can0 can1\n");
  fprintf(stderr, "emucd_64 -sB -T0 /dev/ttyACM0 # -T0: set timing config\n"); // set bit timing config
  fprintf(stderr, "emucd_64 -s7 -d2 -f11 /dev/ttyACM0\n"); // CANFD
  fprintf(stderr, "(Note: emucd_32 for 32-bit OS)\n");
  fprintf(stderr, "\n");
  exit(EXIT_FAILURE);
}

static void get_ini_path (char *dest_rtn, char *ini_name)
{
    char dest[FILE_PATH_MAX];
    // char *setup_ini = "setup.ini";

    memset(dest, 0, sizeof(dest));

    #if defined(__linux__)
        char path[FILE_PATH_MAX];
        int  len, i;

        memset(path, 0, sizeof(path));

        pid_t pid = getpid();

        sprintf(path, "/proc/%d/exe", pid);
        if(readlink(path, dest, FILE_PATH_MAX) >= 0)
        {
            len = strlen(dest);

            for(i=len; i>0; i--)
            {
                if(dest[i] == '/')
                    break;
                else
                    dest[i] = 0;
            }

            strcat(dest, ini_name);
        }
    #elif defined(__QNX__)
        char path[FILE_PATH_MAX];
        int  fd, len, i;

        memset(path, 0, sizeof(path));

        pid_t pid = getpid();

        sprintf(path, "/proc/%d/exefile", pid);

        fd = open(path, O_RDONLY);
        if(fd < 0)
        {
            perror("get execute path");
            exit(1);
        }

        len = read(fd, dest, sizeof(dest)-1);
        if(len < 0)
            exit(1);
        
        close(fd);
    
        for(i=len; i>0; i--)
        {
            if(dest[i] == '/')
                break;
            else
                dest[i] = 0;
        }

        strcat(dest, ini_name);

    #else
        strcat(dest, ini_name);
    #endif
    strcat(dest_rtn, dest);

} /* END: get_ini_setting() */

/*---------------------------------------------------------------------------------*/
static int handler_ini (void *user, const char *section, const char *name, const char *value)
{
    #define MATCH(s, n) strcmp(section, s) == 0 && strcmp(name, n) == 0

    CUSTOMIZED_CONFIG *p_ini = (CUSTOMIZED_CONFIG *)user;

    #define MATCH(s, n) strcmp(section, s) == 0 && strcmp(name, n) == 0
    /* [CANFD_setting] section */
    if(MATCH("CANFD_setting", "NormalBitRate_index"))
    {
        p_ini->NormalBitRate_index = (unsigned char) atoi(value);
    }
    else if(MATCH("CANFD_setting", "DataBitRate_index"))
    {
        p_ini->DataBitRate_index = (unsigned char) atoi(value);
    }
    else if(MATCH("CANFD_setting", "HCLK_index"))
    {
        p_ini->HCLK_index = (unsigned char) atoi(value);
    }
    else if(MATCH("CANFD_setting", "TDCO"))
    {
        p_ini->TDCO = (unsigned char) atoi(value);
    }

    /* [CANFD_TIMING_CONFIG_T] section */
    else if(MATCH("CANFD_TIMING_CONFIG_T", "PreDivider"))
    {
        p_ini->sConfigBitTiming.u8PreDivider = (unsigned char) atoi(value);
    }
    else if(MATCH("CANFD_TIMING_CONFIG_T", "NominalPrescaler"))
    {
        p_ini->sConfigBitTiming.u16NominalPrescaler = (unsigned short) atoi(value);
    }
    else if(MATCH("CANFD_TIMING_CONFIG_T", "NominalRJumpwidth"))
    {
        p_ini->sConfigBitTiming.u8NominalRJumpwidth = (unsigned char) atoi(value);
    }
    else if(MATCH("CANFD_TIMING_CONFIG_T", "NominalPhaseSeg1"))
    {
        p_ini->sConfigBitTiming.u8NominalPhaseSeg1 = (unsigned char) atoi(value);
    }
    else if(MATCH("CANFD_TIMING_CONFIG_T", "NominalPhaseSeg2"))
    {
        p_ini->sConfigBitTiming.u8NominalPhaseSeg2 = (unsigned char) atoi(value);
    }
    else if(MATCH("CANFD_TIMING_CONFIG_T", "NominalPropSeg"))
    {
        p_ini->sConfigBitTiming.u8NominalPropSeg = (unsigned char) atoi(value);
    }
    else if(MATCH("CANFD_TIMING_CONFIG_T", "DataPrescaler"))
    {
        p_ini->sConfigBitTiming.u8DataPrescaler = (unsigned char) atoi(value);
    }
    else if(MATCH("CANFD_TIMING_CONFIG_T", "DataRJumpwidth"))
    {
        p_ini->sConfigBitTiming.u8DataRJumpwidth = (unsigned char) atoi(value);
    }
    else if(MATCH("CANFD_TIMING_CONFIG_T", "DataPhaseSeg1"))
    {
        p_ini->sConfigBitTiming.u8DataPhaseSeg1 = (unsigned char) atoi(value);
    }
    else if(MATCH("CANFD_TIMING_CONFIG_T", "DataPhaseSeg2"))
    {
        p_ini->sConfigBitTiming.u8DataPhaseSeg2 = (unsigned char) atoi(value);
    }
    else if(MATCH("CANFD_TIMING_CONFIG_T", "DataPropSeg"))
    {
        p_ini->sConfigBitTiming.u8DataPropSeg = (unsigned char) atoi(value);
    }


    else 
    {
        return 0;  /* unknown section/name, error */
    }
    return 1;
}


/*------------------------------------------------------------------------------------*/
static void child_handler (int signum)
{
  switch (signum)
  {
    case SIGUSR1:
                  /* exit parent */
                  exit(EXIT_SUCCESS);
                  break;
    case SIGALRM:
    case SIGCHLD:
                  if(arg_info.run_as_daemon) syslog(LOG_NOTICE, "received signal %i on %s", signum, ttypath);
                  else                       printf("received signal %i on %s\n", signum, ttypath);
                  exit_code = EXIT_FAILURE;
                  emucd_running = 0;
                  break;
    case SIGINT:
    case SIGTERM:
                  if(arg_info.run_as_daemon) syslog(LOG_NOTICE, "received signal %i on %s", signum, ttypath);
                  else                       printf("received signal %i on %s\n", signum, ttypath);
                  exit_code = EXIT_SUCCESS;
                  emucd_running = 0;
                  break;
  }
}



/*------------------------------------------------------------------------------------*/
static int look_up_emuc_comport (const char *tty)
{
  int i;

  for(i=0; i<RS232_PORTNR; i++)
    if(strcmp(tty, comports[i]) == 0)
      return i;

  return -1; /* invalid port number for EMUC library */
}

/*------------------------------------------------------------------------------------*/
static int check_can_FD_en_format (const char * FD_en)
{
  int   len;
  int   temp;
  char  FD_en_tmp[2] = {0};

  len = strlen(FD_en);

  if(len < 1 || len > 2)
    return -1;

  /* check FD_en is hex string */
  if(len == 2)
  {
    FD_en_tmp[0] = *FD_en;
    temp = (int) strtol(FD_en_tmp, NULL, 16);
    if((temp != 0) && (temp != 1))
      return -1;
    arg_info.FD_en_1 = temp;

    FD_en_tmp[0] = *(FD_en+1);
    temp = (int) strtol(FD_en_tmp, NULL, 16);
    if((temp != 0) && (temp != 1))
      return -1;
    arg_info.FD_en_2 = temp;
  }
  else
  {
    FD_en_tmp[0] = *FD_en;
    temp = (int) strtol(FD_en_tmp, NULL, 16);
    if((temp != 0) && (temp != 1))
      return -1;
    arg_info.FD_en_1 = temp;
    arg_info.FD_en_2 = temp;
  }

  return 0;
}

/*------------------------------------------------------------------------------------*/
static int check_can_normalrate_format (const char * normalrate)
{
  int   len;
  int   temp;
  char  normalrate_tmp[2] = {0};

  len = strlen(normalrate);

  if(len < 1 || len > 2)
    return -1;

  /* check normalrate is hex string */
  if(len == 2)
  {
    normalrate_tmp[0] = *normalrate;
    temp = (int) strtol(normalrate_tmp, NULL, 16);
    if((temp < 0) || (temp > 0x0C))
      return -1;
    arg_info.normalrate_1 = temp;

    normalrate_tmp[0] = *(normalrate+1);
    temp = (int) strtol(normalrate_tmp, NULL, 16);
    if((temp < 0) || (temp > 0x0C))
      return -1;
    arg_info.normalrate_2 = temp;
  }
  else
  {
    normalrate_tmp[0] = *normalrate;
    temp = (int) strtol(normalrate_tmp, NULL, 16);
    if((temp < 0) || (temp > 0x0C))
      return -1;
    arg_info.normalrate_1 = temp;
    arg_info.normalrate_2 = temp;
  }

  return 0;
}

/*------------------------------------------------------------------------------------*/
static int check_can_datarate_format (const char * datarate)
{
  int   len;
  int   temp;
  char  datarate_tmp[2] = {0};

  len = strlen(datarate);

  if(len < 1 || len > 2)
    return -1;

  /* check datarate is hex string */
  if(len == 2)
  {
    datarate_tmp[0] = *datarate;
    temp = (int) strtol(datarate_tmp, NULL, 16);
    if((temp != 2) && (temp != 4) && (temp != 5))
      return -1;
    arg_info.datarate_1 = temp;

    datarate_tmp[0] = *(datarate+1);
    temp = (int) strtol(datarate_tmp, NULL, 16);
    if((temp != 2) && (temp != 4) && (temp != 5))
      return -1;
    arg_info.datarate_2 = temp;
  }
  else
  {
    datarate_tmp[0] = *datarate;
    temp = (int) strtol(datarate_tmp, NULL, 16);
    if((temp != 2) && (temp != 4) && (temp != 5))
      return -1;
    arg_info.datarate_1 = temp;
    arg_info.datarate_2 = temp;
  }

  return 0;
}



/*------------------------------------------------------------------------------------*/
static int check_can_error_type (const char *errorTypeStr)
{
  int          len;

  len = strlen(errorTypeStr);

  if(len < 1 || len > 2)
    return -1;

  if(atoi(errorTypeStr) == EMUC_DIS_ALL)
    arg_info.errorType = EMUC_DIS_ALL;
  else if(atoi(errorTypeStr) == EMUC_EE_ERR)
    arg_info.errorType = EMUC_EE_ERR;
  else if(atoi(errorTypeStr) == EMUC_BUS_ERR)
    arg_info.errorType = EMUC_BUS_ERR;
  else if(atoi(errorTypeStr) > EMUC_BUS_ERR)
    arg_info.errorType = EMUC_EN_ALL;
  else
    return -2;

  return 0;
}



/*------------------------------------------------------------------------------------*/
static const char *look_up_can_normalrate (int normalrate)
{
  switch (normalrate)
  {
    case 4:   return "100 KBPS";
    case 5:   return "125 KBPS";
    case 6:   return "250 KBPS";
    case 7:   return "500 KBPS";
    case 8:   return "800 KBPS";
    case 9:   return "1   MBPS";
    case 10:  return "400 KBPS";
    default:  return "unknown";
  }
}

/*------------------------------------------------------------------------------------*/
static const char *look_up_can_datarate (int datarate)
{
  switch (datarate)
  {
    case 1:   return "1 MBPS";
    case 2:   return "2 MBPS";
    case 3:   return "3 MBPS";
    case 4:   return "4 MBPS";
    case 5:   return "5 MBPS";
    case 6:   return "6 MBPS";
    case 7:   return "7 MBPS";
    case 8:   return "8 MBPS";
    case 9:   return "9 MBPS";
    case 10:  return "10 MBPS";
    case 11:  return "11 MBPS";
    case 12:  return "12 MBPS";

    default:  return "unknown";
  }
}


/*------------------------------------------------------------------------------------*/
static const char *look_up_can_error_type (int errorType)
{
  switch (errorType)
  {
    case EMUC_DIS_ALL:  return "EMUC_DIS_ALL";
    case EMUC_EE_ERR:   return "EMUC_EE_ERR";
    case EMUC_BUS_ERR:  return "EMUC_BUS_ERR";
    case EMUC_EN_ALL:   return "EMUC_EN_ALL";
    default:            return "unknown";
  }
}

/*------------------------------------------------------------------------------------*/
static char *look_up_xmit_delay_b2s3 (int normalrate)
{
  #define TOTAL_BAUD_SELECT 11

  static char xmit_delay_table[TOTAL_BAUD_SELECT][6] =
  {
    "28000",    /* 5K */
    "14000",    /* 10K */
    "7000",    /* 20K */
    "2800",    /* 50K */
    "1370", /* 100K */
    "1090", /* 125K */
    "535", /* 250K */
    "0", /* 500K */
    "0", /* 800K */
    "0", /* 1M   */
    "250"  /* 400K */
  };

  return xmit_delay_table[normalrate];
}
