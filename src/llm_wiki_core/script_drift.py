from __future__ import annotations

import hashlib
import re
from pathlib import Path

from .config import CURRENT_RUNTIME_CONTRACT


SCRIPT_PATHS = ('scripts/query.py', 'scripts/wiki_graph.py', 'scripts/lint.py', 'scripts/render.py', 'scripts/eval.py')
KNOWN_LEGACY_HASHES = {
    "scripts/eval.py": {"50c38c75ca02b2f0ba14af19b1e8ce812df270df37781107f4a073dd70e19460"},
    "scripts/render.py": {"d38530bf4c2b07b370c2bc5f64ef7e1c1a07e52a01be8592ce47504fa3dc7faf"},
    "scripts/lint.py": {"ba43604084e82cb3c1ecc199a79852dcbbf2d5efde78f98f4bd1893b3cd7f292"},
    "scripts/query.py": {
        "43238f69829528f4023fd7aa09e145a6dfc397cbc3da53ac77329cd85870bb68",
        "bffd4faafec4790dfb99a93951b1a99682d21a1ae5f893a1c22ef185bb9531aa",
    },
    "scripts/wiki_graph.py": {
        "0a683810a517f44b1465820df2892694fd21982259c208a5bb752955dba3d90f",
    },
}
KNOWN_CUSTOMIZATION_HASHES = {
    "scripts/query.py": {
        "d9afe23364b5a96b7d0778526e09caa23f23f7feb5af6729c370dc549cf80666": ("exclude_directory:.agents",),
        "0c1f3c16ae0c7258b63c3747addc71c2d699c5a2787e1d3ef9c78af5ab824b49": (
            "exclude_directory:.agents",
        ),
    },
    "scripts/wiki_graph.py": {
        "523ab3fe69f617c99939b2a308eba0fbd13cf7697b8a71793230f2b562f53273": (
            "exclude_directory:.agents",
        ),
    },
}
ADAPTER_MARKER = f"# llm-wiki-adapter runtime_contract={CURRENT_RUNTIME_CONTRACT}"
KNOWN_PREVIOUS_ADAPTER_HASHES = {
    "scripts/query.py": {
        "9f03b60619f0f038ab455426560e047271669f3054cb7ebb24bf4aa7564a4f02",
    },
    "scripts/wiki_graph.py": {
        "5bb0ee0e6007acb2f8acd3969657a6c2f245f484a265e253c3793470857eada9",
    },
}

KNOWN_ADAPTER_HASHES = {
    "scripts/eval.py": {"ebb04f799fb0dcdb2bf8bba963c22df23ee38b95e1fc5972456d907607cb486b"},
    "scripts/render.py": {"5376a956d84a7404db4be0e21c9bd0ba38d0d8f7895760ac900e4127893550c0"},
    "scripts/lint.py": {"37c6bf45b588c02f5f3ef219420755c768415ec3fa1a9c6600bfaa7b1b42b35d"},
    "scripts/query.py": {
        "99aa2ae7b0936034284d1ab1ac8addd39c8960d92792672cebdf8097afd70b24",
    },
    "scripts/wiki_graph.py": {
        "9f3de8a822e1bd0c01f9b77f97cbf2f02865d14bb407b65a5e92bcc9f2f4fc24",
    },
}


def inspect_scripts(wiki_root: str | Path) -> dict[str, dict]:
    root = Path(wiki_root).expanduser().resolve()
    return {relative: inspect_script(root / relative, relative) for relative in SCRIPT_PATHS}


def inspect_script(path: Path, relative: str) -> dict:
    if not path.is_file():
        return {"status": "missing", "sha256": None}
    content = path.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    text = content.decode("utf-8", errors="replace")
    if digest in KNOWN_ADAPTER_HASHES.get(relative, set()):
        status = "compatible_adapter"
        customizations: tuple[str, ...] = ()
    elif digest in KNOWN_PREVIOUS_ADAPTER_HASHES.get(relative, set()):
        status = "outdated_adapter"
        customizations = ()
    elif digest in KNOWN_LEGACY_HASHES.get(relative, set()):
        status = "canonical_legacy_copy"
        customizations = ()
    elif digest in KNOWN_CUSTOMIZATION_HASHES.get(relative, {}):
        status = "supported_customization"
        customizations = KNOWN_CUSTOMIZATION_HASHES[relative][digest]
    else:
        status = "modified_unknown"
        customizations = ()
    result = {"status": status, "sha256": digest, "customizations": list(customizations)}
    marker = re.search(r"(?m)^# llm-wiki-adapter runtime_contract=([0-9]+)$", text)
    if marker is not None and status == "modified_unknown":
        result["claimed_adapter_contract"] = marker.group(1)
    return result
