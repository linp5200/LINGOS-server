/**
 * @file    src/core/eoc.h
 * @brief   LINGOS Error Out Code (EOC) registry
 * @version LN-0.25.0
 *
 * EOC format: EOC-<CATEGORY>-<5 digits>
 * Numeric part is the stable compatibility key; never renumber.
 */

#ifndef CORE_EOC_H
#define CORE_EOC_H

#include <stdio.h>
#include <stddef.h>

/* BOOT */
#define EOC_BOOT_UNEXPECTED_SHUTDOWN        80010
#define EOC_BOOT_STAGE_FAILED               80011
#define EOC_BOOT_KERNEL_OR_INITRAMFS_BAD    80012
#define EOC_BOOT_ROOTFS_MOUNT_FAILED        80013
#define EOC_BOOT_CORE_DEPENDENCY_FAILED     80014
#define EOC_BOOT_WEB_START_FAILED           80015
#define EOC_BOOT_DSH_START_FAILED           80016
#define EOC_BOOT_PERMISSION_FAILED          80017
#define EOC_BOOT_UPDATE_ROLLBACK_FAILED     80018
#define EOC_BOOT_UNKNOWN                    80019
#define EOC_BOOT_KERNEL_PANIC               80020
#define EOC_BOOT_KERNEL_OOPS                80021
#define EOC_BOOT_AUTO_REPAIR_FAILED         80022
#define EOC_BOOT_DIAGNOSTIC_EXPORT_FAILED   80023

/* SVC */
#define EOC_SVC_DIED                        80101
#define EOC_SVC_PANIC                       80102
#define EOC_SVC_TIMEOUT                     80103
#define EOC_SVC_OOM                         80104
#define EOC_SVC_DEPENDENCY                  80105
#define EOC_SVC_CONFIG                      80106

/* WEB */
#define EOC_WEB_CRASHED                     80201
#define EOC_WEB_UNHANDLED_EXCEPTION         80202
#define EOC_WEB_HEALTH_TIMEOUT              80203
#define EOC_WEB_PORT_IN_USE                 80204
#define EOC_WEB_OOM                         80205

/* DSH / AI */
#define EOC_DSH_CRASHED                     80301
#define EOC_DSH_START_TIMEOUT               80302
#define EOC_DSH_SESSION_ERROR               80303
#define EOC_DSH_AI_REQUEST_FAILED           80304
#define EOC_DSH_AI_UNAVAILABLE              80305
#define EOC_DSH_OOM                         80306

/* PLG / MCP */
#define EOC_PLG_MCP_CRASHED                 80401
#define EOC_PLG_CRASHED                     80402
#define EOC_PLG_LOAD_FAILED                 80403
#define EOC_PLG_MANIFEST_INVALID            80404
#define EOC_PLG_PERMISSION_DENIED           80405

/* TUI */
#define EOC_TUI_PANIC                       80501
#define EOC_TUI_DISCONNECTED                80502
#define EOC_TUI_TERMINAL_INIT_FAILED        80503
#define EOC_TUI_ASSET_LOAD_FAILED           80504

/* RES */
#define EOC_RES_DISK_FULL                   80601
#define EOC_RES_FILESYSTEM_CORRUPT          80602
#define EOC_RES_SYSTEM_OOM                  80603
#define EOC_RES_THERMAL                     80604
#define EOC_RES_POWER_LOSS                  80605
#define EOC_RES_STORAGE_UNAVAILABLE         80606
#define EOC_RES_MEMORY_PRESSURE             80607

static inline const char *eoc_category(int code) {
    if (code >= 80010 && code < 80100) return "BOOT";
    if (code >= 80100 && code < 80200) return "SVC";
    if (code >= 80200 && code < 80300) return "WEB";
    if (code >= 80300 && code < 80400) return "DSH";
    if (code >= 80400 && code < 80500) return "PLG";
    if (code >= 80500 && code < 80600) return "TUI";
    if (code >= 80600 && code < 80700) return "RES";
    if (code >= 50000 && code < 60000) return "NET";
    if (code >= 20000 && code < 30000) return "SEC";
    if (code >= 70000 && code < 80000) return "SEC";
    if (code >= 89000 && code < 90000) return "UPD";
    return "UNK";
}

static inline void eoc_format(int code, char *buf, size_t size) {
    if (!buf || size == 0) return;
    snprintf(buf, size, "EOC-%s-%05d", eoc_category(code), code);
}

#endif /* CORE_EOC_H */
