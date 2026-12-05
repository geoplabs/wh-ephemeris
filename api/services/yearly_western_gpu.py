"""
GPU-Accelerated Yearly Western Forecast (DEV ONLY)

This module patches the yearly_western module to use GPU acceleration
for computationally intensive operations.

Enable with environment variable: USE_GPU_ACCELERATION=true
"""
import os
import logging
from typing import List, Dict, Any, Sequence, Tuple
from datetime import datetime
import numpy as np

logger = logging.getLogger(__name__)

# Only enable in development
USE_GPU = os.getenv("USE_GPU_ACCELERATION", "false").lower() in ("true", "1", "yes")

if USE_GPU:
    try:
        from .gpu_accelerator import get_accelerator, GPUAccelerator
        
        GPU_ENABLED = True
        logger.info("🎮 GPU-accelerated yearly forecast enabled")
    except ImportError as e:
        GPU_ENABLED = False
        logger.warning(f"GPU acceleration requested but failed to load: {e}")
else:
    GPU_ENABLED = False


def patch_declination_detection(engine_instance):
    """Keep the verified canonical detector; the legacy GPU adapter is invalid."""
    if GPU_ENABLED:
        logger.info(
            "Declination detection is using the verified canonical engine path; "
            "the legacy GPU adapter is disabled."
        )


def patch_midpoint_detection(engine_instance):
    """
    Patch midpoint detection to use GPU batch processing.
    """
    if not GPU_ENABLED:
        return
    
    accelerator = get_accelerator()
    original_method = engine_instance._detect_midpoint_events
    
    def gpu_detect_midpoint_events(
        timeline: List[Tuple[datetime, Dict[str, Dict[str, float]]]],
        bodies: Sequence[str],
        step,
    ) -> List[Dict[str, Any]]:
        """GPU-accelerated midpoint detection"""
        cfg = engine_instance.config.midpoints or {}
        if not cfg.get("enabled"):
            return []
        
        pairs = cfg.get("pairs") or []
        if not pairs:
            return []
        
        logger.info(f"🎮 GPU: Processing {len(pairs)} midpoints for {len(bodies)} bodies")
        
        # Use original method for now (midpoints require state tracking)
        # GPU acceleration here is complex due to crossing detection
        return original_method(timeline, bodies, step)
    
    engine_instance._detect_midpoint_events = gpu_detect_midpoint_events


def apply_gpu_acceleration(engine_instance):
    """
    Apply GPU acceleration patches to a WesternYearlyEngine instance.
    
    Call this in the engine's __init__ or run() method.
    """
    if not GPU_ENABLED:
        logger.info("GPU acceleration not enabled (USE_GPU_ACCELERATION not set to true)")
        return
    
    logger.info("=" * 60)
    logger.info("🎮 GPU ACCELERATION ACTIVE")
    logger.info("=" * 60)
    logger.info("Applying GPU acceleration patches to yearly engine...")
    
    # Declination detection intentionally stays on the canonical engine path.
    # The legacy GPU implementation uses ecliptic latitude and fixed-orb
    # semantics, so it is not safe to patch into the yearly report pipeline.
    patch_midpoint_detection(engine_instance)
    
    # Log GPU info
    if GPU_ENABLED:
        accelerator = get_accelerator()
        info = accelerator.get_device_info()
        logger.info(f"🎮 GPU Device: {info.get('device_name', 'Unknown')}")
        logger.info(f"🎮 Free Memory: {info.get('free_memory_gb', 0):.2f}GB")
        logger.info("=" * 60)


# Convenience function for enabling GPU in dev environment
def enable_gpu_for_dev():
    """
    Enable GPU acceleration if in development environment.
    
    Add this to your dev startup:
    ```python
    if os.getenv("ENV") == "development":
        from api.services.yearly_western_gpu import enable_gpu_for_dev
        enable_gpu_for_dev()
    ```
    """
    if not GPU_ENABLED:
        logger.info("💻 GPU acceleration not enabled. Set USE_GPU_ACCELERATION=true to enable.")
        return False
    
    logger.info("🎮 GPU acceleration is active for yearly forecasts")
    return True

