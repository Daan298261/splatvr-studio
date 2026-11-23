.PHONY: verify build

verify:
	bash scripts/verify.sh

build:
	.venv/bin/python scripts/build_wheel.py --outdir dist
