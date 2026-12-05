"""Run both read-only movie audits from the PythonScraper repository root."""

from scripts.audit_common import audit_paths, print_summary
from scripts.audit_library import audit_library
from scripts.audit_naming import audit_naming


def main():
    root, output = audit_paths("Generate movie library and naming audit reports.")
    print_summary("LIBRARY", audit_library(root, output), output)
    print_summary("NAMING", audit_naming(root, output), output)


if __name__ == "__main__":
    main()
