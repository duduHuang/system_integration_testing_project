#ifndef __LIB_EMUC_2_H__
#define __LIB_EMUC_2_H__

#ifdef __cplusplus
extern "C"
{
#endif

#include <stdbool.h>

#if defined(_WIN32)
  #define    MAX_COM_NUM    256
#else
  #define    MAX_COM_NUM    68
#endif

#define    VER_LEN          16
#define    CAN_NUM          2
#define    DATA_LEN         8
#define    DATA_LEN_ERR     6
#define    TIME_CHAR_NUM    13
#define    ID_RANGE_NUM     16

#define    CANFD_DATA_LEN   64
#define    CUSTOM_OPT_SIZE  2


typedef struct
{
  char   fw   [VER_LEN];
  char   api  [VER_LEN];
  char   model[VER_LEN];

} VER_INFO;


typedef struct
{
  int           CAN_port;
  int           flt_type;
  unsigned int  flt_id;
  unsigned int  mask;

} FILTER_INFO;


typedef struct
{
  int           active;
  int           type;
  unsigned int  head;
  unsigned int  tail;

} ID_RANGE_INFO;

typedef struct
{
  bool          sts;
  ID_RANGE_INFO id_range[ID_RANGE_NUM];

} RANGE_FILTER_INFO;


typedef struct
{
  unsigned char  baud       [CAN_NUM];
  unsigned char  mode       [CAN_NUM];
  unsigned char  flt_type   [CAN_NUM];
  unsigned int   flt_id     [CAN_NUM];  
  unsigned int   flt_mask   [CAN_NUM];
  unsigned char  err_set;

} CFG_INFO;

typedef struct
{
  unsigned char  baud       [CAN_NUM];
  unsigned char  mode       [CAN_NUM];
  unsigned char  flt_type   [CAN_NUM];
  unsigned int   flt_id     [CAN_NUM];  
  unsigned int   flt_mask   [CAN_NUM];
  unsigned char  err_set;

  unsigned char  fdf_en     [CAN_NUM];
  unsigned char  datarate   [CAN_NUM];

} CANFD_CFG_INFO;

typedef struct
{
  unsigned char  CAN1_DataRate;
  unsigned char  CAN1_FDF_EN;
  unsigned char  CAN2_DataRate;
  unsigned char  CAN2_FDF_EN;
} CFG_CANFD;

typedef struct
{
    unsigned int    second;
    unsigned int    micro_second;
} TIME_ST_T;

typedef struct
{
  int           CAN_port;
  int           id_type;
  int           rtr;
  int           dlc;
  int           msg_type;
  int           brs;
  int           esi;
  int           fdf;

  char          recv_time[TIME_CHAR_NUM];
  unsigned int  id;
  unsigned char data     [CANFD_DATA_LEN];
  unsigned char data_err [CAN_NUM][DATA_LEN_ERR];
  TIME_ST_T     timestamp;

} CAN_FRAME_INFO;

typedef struct
{
    unsigned char  u8PreDivider;
    unsigned short u16NominalPrescaler;
    unsigned char  u8NominalRJumpwidth;
    unsigned char  u8NominalPhaseSeg1;
    unsigned char  u8NominalPhaseSeg2;
    unsigned char  u8NominalPropSeg;
    

    unsigned char  u8DataPrescaler;
    unsigned char  u8DataRJumpwidth;
    unsigned char  u8DataPhaseSeg1;
    unsigned char  u8DataPhaseSeg2;
    unsigned char  u8DataPropSeg;

} CANFD_TIMING_CONFIG_T;

typedef struct
{
    unsigned char                     Customized_OPT_INDEX;
    unsigned char                     NormalBitRate_index;
    unsigned char                     DataBitRate_index;
    unsigned char                     HCLK_index;
    unsigned char                     TDCO;
    CANFD_TIMING_CONFIG_T             sConfigBitTiming;

} CUSTOMIZED_CONFIG;


typedef struct
{
  unsigned int      cnt;
  unsigned int      interval;

  CAN_FRAME_INFO   *can_frame_info;

} NON_BLOCK_INFO;


typedef struct
{
  int   com_port;
  int   size_send;
  int   size_rtn;

  unsigned char send_buf[256];
  unsigned char rtn_buf [256];

} TEST_INFO;

typedef struct
{
  int      total_com;
  int      com_index[MAX_COM_NUM];
} COM_NODE;

enum
{
  CUSTOM_OPT_0 = 0,
  CUSTOM_OPT_1
};

enum
{
  EMUC_CAN_1 = 0,
  EMUC_CAN_2
};


enum
{
  EMUC_BAUDRATE_5K,
  EMUC_BAUDRATE_10K,
  EMUC_BAUDRATE_20K,
  EMUC_BAUDRATE_50K,
  EMUC_BAUDRATE_100K,
  EMUC_BAUDRATE_125K,
  EMUC_BAUDRATE_250K,
  EMUC_BAUDRATE_500K,
  EMUC_BAUDRATE_800K,
  EMUC_BAUDRATE_1M,
  EMUC_BAUDRATE_400K,
  CUSTOM_OPT0,
  CUSTOM_OPT1
};

enum
{
  CAN_DATARATE_2M = 2,
  CAN_DATARATE_4M = 4,
  CAN_DATARATE_5M = 5
};

enum
{
  FREQ_50MHZ,
  FREQ_75MHZ,
  FREQ_80MHZ,
  FREQ_100MHZ,
  FREQ_125MHZ,
  FREQ_150MHZ,
  FREQ_175MHZ,
  FREQ_180MHZ,
  FREQ_192MHZ,
  FREQ_200MHZ 
};

enum
{
  EMUC_BRS_OFF = 0,
  EMUC_BRS_ON
};

enum
{
  EMUC_FDF_OFF = 0,
  EMUC_FDF_ON
};

enum
{
  EMUC_INACTIVE = 0,
  EMUC_ACTIVE
};


enum
{
  EMUC_NORMAL = 0,
  EMUC_LISTEN
};


enum
{
  EMUC_SID = 1,
  EMUC_EID
};

enum
{
  EMUC_RANGE_FILTER_NONE = 0,
  EMUC_RANGE_FILTER_DIS,
  EMUC_RANGE_FILTER_EN,
  EMUC_RANGE_FILTER_CLR,
};

enum
{
  EMUC_DIS_RTR = 0,
  EMUC_EN_RTR
};


enum
{
  EMUC_DIS_ALL = 0,
  EMUC_EE_ERR = 1,
  EMUC_ROM_ERR = 1,
  EMUC_BUS_ERR,
  EMUC_EN_ALL = 255
};


enum
{
  EMUC_DATA_TYPE = 0,
  EMUC_EEERR_TYPE = 1,
  EMUC_ROMERR_TYPE = 1,
  EMUC_BUSERR_TYPE,
  EMUC_GETBUS_TYPE,
  EMUC_BUSERR_PSR_TYPE
};


#if defined(__linux__) || defined(__QNX__)
#if defined(_STATIC)
int EMUCOpenDevice          (int com_port);
int EMUCOpenDeviceSCT       (int com_port);
int EMUCCloseDevice         (int com_port);
int EMUCShowVer             (int com_port, VER_INFO *ver_info);
int EMUCResetCAN            (int com_port);
int EMUCClearFilter         (int com_port, int CAN_port);
int EMUCInitCAN             (int com_port, int CAN1_sts,  int CAN2_sts);
int EMUCSetBaudRate         (int com_port, int CAN1_baud, int CAN2_baud);
int EMUCSetMode             (int com_port, int CAN1_mode, int CAN2_mode);
int EMUCInitRangeFilter     (int com_port, int CAN1_act,  int CAN2_act);
int EMUCGetRangeFilter      (int com_port, RANGE_FILTER_INFO *CAN1, RANGE_FILTER_INFO *CAN2);
int EMUCSetRangeFilter      (int com_port, RANGE_FILTER_INFO *CAN1, RANGE_FILTER_INFO *CAN2);
int EMUCSetFilter           (int com_port, FILTER_INFO *filter_info);
int EMUCSetErrorType        (int com_port, int err_type);
int EMUCGetCfg              (int com_port, CFG_INFO *cfg_info);
int EMUCExpCfg              (int com_port, const char *file_name);
int EMUCImpCfg              (int com_port, const char *file_name);
int EMUCSend                (int com_port, CAN_FRAME_INFO *can_frame_info);
int EMUCReceive             (int com_port, CAN_FRAME_INFO *can_frame_info);
int EMUCReceiveNonblock     (int com_port, NON_BLOCK_INFO *non_block_info);
int EMUCGetBusError         (int com_port);
int EMUCSetRecvBlock        (int com_port, bool is_enable);
int EMUCOpenSocketCAN       (int com_port, int *fd);

int EMUCReceive_CANFD       (int com_port, CAN_FRAME_INFO *canfd_frame_info);
int EMUCSend_CANFD          (int com_port, CAN_FRAME_INFO *canfd_frame_info);
int EMUCSetCFG_CANFD        (int com_port, CFG_CANFD *cfg_canfd);
int EMUCGetCFG_CANFD        (int com_port, CANFD_CFG_INFO *canfd_cfg_info);
int EMUCSet_TimingCFG_CANFD (int com_port, CUSTOMIZED_CONFIG *timing_cfg);
int EMUCGet_TimingCFG_CANFD (int com_port, CUSTOMIZED_CONFIG *timing_cfg, unsigned char custom_opt_index);
int EMUCFlexibleVCOM        (int com_port);
#endif
#endif

typedef int(*EMUC_OPEN_DEVICE)          (int com_port);
typedef int(*EMUC_OPEN_DEVICE_SCT)      (int com_port);
typedef int(*EMUC_CLOSE_DEVICE)         (int com_port);
typedef int(*EMUC_SHOW_VER)             (int com_port, VER_INFO *ver_info);
typedef int(*EMUC_RESET_CAN)            (int com_port);
typedef int(*EMUC_CLEAR_FILTER)         (int com_port, int CAN_port);
typedef int(*EMUC_INIT_CAN)             (int com_port, int CAN1_sts, int CAN2_sts);
typedef int(*EMUC_SET_BAUDRATE)         (int com_port, int CAN1_baud, int CAN2_baud);
typedef int(*EMUC_SET_MODE)             (int com_port, int CAN1_mode, int CAN2_mode);
typedef int(*EMUC_INIT_RANGE_FILTER)    (int com_port, int CAN1_act,  int CAN2_act);
typedef int(*EMUC_GET_RANGE_FILTER)     (int com_port, RANGE_FILTER_INFO *CAN1, RANGE_FILTER_INFO *CAN2);
typedef int(*EMUC_SET_RANGE_FILTER)     (int com_port, RANGE_FILTER_INFO *CAN1, RANGE_FILTER_INFO *CAN2);
typedef int(*EMUC_SET_FILTER)           (int com_port, FILTER_INFO *filter_info);
typedef int(*EMUC_SET_ERROR_TYPE)       (int com_port, int err_type);
typedef int(*EMUC_GET_CFG)              (int com_port, CFG_INFO *cfg_info);
typedef int(*EMUC_EXP_CFG)              (int com_port, const char *file_name);
typedef int(*EMUC_IMP_CFG)              (int com_port, const char *file_name);
typedef int(*EMUC_SEND)                 (int com_port, CAN_FRAME_INFO *can_frame_info);
typedef int(*EMUC_RECEIVE)              (int com_port, CAN_FRAME_INFO *can_frame_info);
typedef int(*EMUC_RECEIVE_NON_BLOCK)    (int com_port, NON_BLOCK_INFO *non_block_info);
typedef int(*EMUC_GET_BUS_ERROR)        (int com_port);
typedef int(*EMUC_SET_RECV_BLOCK)       (int com_port, bool is_enable);
typedef int(*EMUC_RECEIVE_CANFD)        (int com_port, CAN_FRAME_INFO *can_frame_info);
typedef int(*EMUC_SEND_CANFD)           (int com_port, CAN_FRAME_INFO *canfd_frame_info);
typedef int(*EMUC_SET_CFG_CANFD)        (int com_port, CFG_CANFD *cfg_canfd);
typedef int(*EMUC_GET_CFG_CANFD)        (int com_port, CANFD_CFG_INFO *canfd_cfg_info);
typedef int(*EMUC_SET_TIMINGCFG_CANFD)  (int com_port, CUSTOMIZED_CONFIG *timing_cfg);
typedef int(*EMUC_GET_TIMINGCFG_CANFD)  (int com_port, CUSTOMIZED_CONFIG *timing_cfg, unsigned char custom_opt_index);

#ifdef __cplusplus
}
#endif

#endif