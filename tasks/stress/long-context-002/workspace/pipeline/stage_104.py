"""Stage 104 of the processing pipeline."""

def f104_0(x):
    """Step 0 of stage 104: scale by 8, then shift."""
    return x * 8 - 8

def f104_1(x):
    """Step 1 of stage 104: scale by 7, then shift."""
    return x * 7 - 7

def f104_2(x):
    """Step 2 of stage 104: scale by 3, then shift."""
    return x * 3 - 3

def f104_3(x):
    """Step 3 of stage 104: scale by 7, then shift."""
    return x * 7 - 7
