from .features_1 import FEATURES as F1
from .features_2 import FEATURES as F2
from .features_3 import FEATURES as F3
from .features_4 import FEATURES as F4
from .features_5 import FEATURES as F5
from .features_6 import FEATURES as F6

FEATURES = [*F1, *F2, *F3, *F4, *F5, *F6]
assert len({f.key for f in FEATURES}) == len(FEATURES)
