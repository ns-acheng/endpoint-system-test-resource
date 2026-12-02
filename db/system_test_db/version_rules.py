"""Product-version rules shared by the final cut (final_snapshot.py, db.py clone-release).

A patch line is a build X.M.N.build with M = 1..99, for example 140.1.0.2781 and 140.1.4.2805: a patch of a monthly release, not
the monthly build itself (X.0.0.build) and not a feature build (X.100.100.build). A final cut never contains a patch line, so
its runs are dropped when a release is cloned into release-<N>-final and are ignored when the keep list is classified.

report.py keeps its own, wider NONEHF_DROP_RE (EHF builds X.0.N.build as well) for the "Non-EHF" page filter; this module is the
narrower rule the final cut applies.
"""

import re

PATCH_LINE_RE = r"^\d+\.[1-9]\d?\.\d+\.\d+$"
_PATCH_LINE = re.compile(PATCH_LINE_RE)


def ehf_re(release):
    """The EHF rule of an ehf-final cut: "n.0.x or n.1.x or n.y.x all ehf" "as y and x not both 0" (typed in chat, 2026-12-02),
    and a feature build is not one: "144.100.100.10450 ... this is feature build, not ehf" (typed in chat, same day), so y and x
    both 100 is out. 144.0.1.2875, 144.1.0.2900 and 144.2.3.3000 are EHF of release 144; the monthly 144.0.0.7430, 144.100.100.x
    and another major are not."""
    return r"^%d\.(?!0\.0\.|100\.100\.)\d+\.\d+\.\d+$" % int(release)


def is_ehf(version, release):
    """True when the product version is an EHF build of the release (see ehf_re); False for None."""
    return bool(version and re.match(ehf_re(release), version))


def is_patch_line(version):
    """True for a product version such as 140.1.4.2805; False for None, a monthly, an EHF or a feature build."""
    return bool(version and _PATCH_LINE.match(version))
