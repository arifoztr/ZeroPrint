"""REST API routes facade for ZeroPrint server (backwards-compatible re-exports)."""

from __future__ import annotations

import logging
import socket

from core.sanitizer import FileSanitizer, SecurityViolationError
from server.routers import router
from server.routers.accounting import (
    export_accounting_report,
    get_accounting_daily_report,
    get_print_history,
)
from server.routers.common import (
    MAX_FILE_SIZE,
    AutopilotStartRequest,
    BatchPrintRequest,
    JobMoveRequest,
    JobReorderRequest,
    JobSettingsUpdateRequest,
    JobVipRequest,
    KioskConfigRequest,
    PrintRequest,
    SnmpPrinterConfigRequest,
    SuppliesResetRequest,
    _process_uploaded_payload,
    _read_upload_files,
    execute_print_job,
    get_challenge,
    get_effective_client_ip,
    get_local_lan_ip,
    health_check,
    is_tunnel_request,
    list_printers,
    queue_status,
)
from server.routers.jobs import (
    cancel_bundle,
    cancel_job,
    get_public_job_status,
    list_bundles,
    list_jobs,
    move_job_route,
    preview_document,
    print_bundle,
    print_job,
    print_jobs_batch_route,
    reorder_jobs_route,
    set_bundle_vip_route,
    set_job_vip_route,
    update_kiosk_job_settings_route,
    upload_document,
)
from server.routers.kiosk import (
    get_autopilot_status_route,
    get_kiosk_qr,
    get_kiosk_tunnel,
    start_autopilot_route,
    stop_autopilot_route,
    update_kiosk_config,
)
from server.routers.supplies import (
    get_kiosk_snmp_config,
    get_kiosk_supplies,
    reset_kiosk_supplies,
    update_kiosk_snmp_config,
)
from server.state import get_state
from spooler.win_spooler import resolve_target_printer

logger = logging.getLogger(__name__)

__all__ = [
    "MAX_FILE_SIZE",
    "AutopilotStartRequest",
    "BatchPrintRequest",
    "FileSanitizer",
    "JobMoveRequest",
    "JobReorderRequest",
    "JobSettingsUpdateRequest",
    "JobVipRequest",
    "KioskConfigRequest",
    "PrintRequest",
    "SecurityViolationError",
    "SnmpPrinterConfigRequest",
    "SuppliesResetRequest",
    "_process_uploaded_payload",
    "_read_upload_files",
    "cancel_bundle",
    "cancel_job",
    "execute_print_job",
    "export_accounting_report",
    "get_accounting_daily_report",
    "get_autopilot_status_route",
    "get_challenge",
    "get_effective_client_ip",
    "get_kiosk_qr",
    "get_kiosk_snmp_config",
    "get_kiosk_supplies",
    "get_kiosk_tunnel",
    "get_local_lan_ip",
    "get_print_history",
    "get_public_job_status",
    "get_state",
    "health_check",
    "is_tunnel_request",
    "list_bundles",
    "list_jobs",
    "list_printers",
    "move_job_route",
    "preview_document",
    "print_bundle",
    "print_job",
    "print_jobs_batch_route",
    "queue_status",
    "reorder_jobs_route",
    "reset_kiosk_supplies",
    "resolve_target_printer",
    "router",
    "set_bundle_vip_route",
    "set_job_vip_route",
    "socket",
    "start_autopilot_route",
    "stop_autopilot_route",
    "update_kiosk_config",
    "update_kiosk_job_settings_route",
    "update_kiosk_snmp_config",
    "upload_document",
]
