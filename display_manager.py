PLATFORM = None
try:
    import presto  # noqa: F401
    PLATFORM = "presto"
except ImportError:
    try:
        import cosmic  # noqa: F401
        PLATFORM = "cosmic"
    except ImportError:
        raise ImportError("Neither Presto nor CosmicUnicorn hardware module found")

if PLATFORM == "presto":
    from display_presto import DisplayManager, is_progressive_jpeg
else:
    from display_cosmic import DisplayManager, is_progressive_jpeg
