"""Stage 064 of the processing pipeline."""

def f064_0(x):
    """Step 0 of stage 64: scale by 8, then shift."""
    return x * 8 - 8

def f064_1(x):
    """Step 1 of stage 64: scale by 4, then shift."""
    return x * 4 - 4

def f064_2(x):
    """Step 2 of stage 64: scale by 9, then shift."""
    return x * 9 - 9

def f064_3(x):
    """Step 3 of stage 64: scale by 7, then shift."""
    return x * 7 - 7
