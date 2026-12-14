# Bundled 115driver binaries

Built in this delivery workspace from unmodified upstream source:
https://github.com/SheltonZhu/115driver/tree/35be308463842bf50165f625cae680f47c01a89c
Commit: 35be308463842bf50165f625cae680f47c01a89c
Build tool: Go 1.23.4 linux/amd64, official archive SHA256
6924efde5de86fe277676e929dc9917d466efa02fb934197bc2eba35d5680971
Go module dependencies fetched via standard module proxy/checksum DB.
These are bundled builds, not official release assets.

```bash
CGO_ENABLED=0 GOOS=linux GOARCH=arm64 GOTOOLCHAIN=local go build -trimpath \
  -ldflags '-s -w -X github.com/SheltonZhu/115driver/cli/cmd.version=35be3084' \
  -o 115driver ./cmd/115driver
# repeat with GOARCH=amd64 for x86_64
```

ARM64 executable SHA256: 6cc0bff7f46904f5e8a0417841028ec975b6c7921e1d62fe5c7c35c880147fcc
AMD64 executable SHA256: b561e472446b9605a8ba255aad210670de3566634a0f9e6c48778d83c92a9c3e
Both verified ELF architecture and static linkage; AMD64 --version and ls --help executed successfully.
ARM64 native execution requires N1 or another ARM64 Linux host.
Archive SHA256 pinned in driver_bundle.py, license texts in LICENSES.
