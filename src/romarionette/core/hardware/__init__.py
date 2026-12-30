"""Hardware export, isolation, DDS, deployment, and continuous CI/CD pipeline engine."""

from romarionette.core.hardware.arm64_parity import (
    ArchParityReport,
    ArchParityResult,
    verify_arch_parity,
)
from romarionette.core.hardware.dds import (
    RenderedDdsConfig,
    probe_dds_peers,
    render_dds_config,
)
from romarionette.core.hardware.deployer import (
    DeployResult,
    HardwareDeployReport,
    build_deploy_plan,
    deploy_robots,
    execute_deploy,
)
from romarionette.core.hardware.gates import (
    ExportGateCheck,
    ExportGateError,
    ExportGateReport,
    resolve_calibration_file,
    run_export_gates,
    sha256_file,
    verify_model_sha256,
)
from romarionette.core.hardware.isolation import (
    IsolationViolationError,
    ResolvedRobotPackages,
    audit_robot_isolation,
    parse_package_xml_deps,
    resolve_robot_packages,
)
from romarionette.core.hardware.packager import (
    build_export_manifest,
    generate_udev_rules,
    write_export_bundle,
    write_hardware_export,
)
from romarionette.core.hardware.pipeline import (
    VALID_STAGES,
    PipelineReport,
    PipelineStageResult,
    run_hardware_pipeline,
)
from romarionette.core.hardware.session import (
    HardwareDebugReport,
    collect_hardware_debug_report,
    merge_robot_bundles,
    render_physical_evidence_svg,
)

__all__ = [
    "VALID_STAGES",
    "ArchParityReport",
    "ArchParityResult",
    "DeployResult",
    "ExportGateCheck",
    "ExportGateError",
    "ExportGateReport",
    "HardwareDebugReport",
    "HardwareDeployReport",
    "IsolationViolationError",
    "PipelineReport",
    "PipelineStageResult",
    "RenderedDdsConfig",
    "ResolvedRobotPackages",
    "audit_robot_isolation",
    "build_deploy_plan",
    "build_export_manifest",
    "collect_hardware_debug_report",
    "deploy_robots",
    "execute_deploy",
    "generate_udev_rules",
    "merge_robot_bundles",
    "parse_package_xml_deps",
    "probe_dds_peers",
    "render_dds_config",
    "render_physical_evidence_svg",
    "resolve_calibration_file",
    "resolve_robot_packages",
    "run_export_gates",
    "run_hardware_pipeline",
    "sha256_file",
    "verify_arch_parity",
    "verify_model_sha256",
    "write_export_bundle",
    "write_hardware_export",
]
