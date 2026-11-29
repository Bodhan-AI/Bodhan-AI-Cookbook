"""Write the synthetic sample forms (and their ground truth) to sample_data/.

    python tools/make_sample_forms.py [--font-dir DIR]

See form_saathi/samples.py for what is drawn and why.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from form_saathi.samples import main  # noqa: E402

if __name__ == "__main__":
    main()
