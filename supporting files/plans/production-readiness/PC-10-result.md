# PC-10 — International PDF names

**Status:** Resolved for the tested scripts on Windows and in the Linux backend image.

The vector export now selects and embeds script-appropriate fonts for mixed-script headings and endpoint text. Devanagari uses ReportLab's shaping support. The Latin layout and vector chart remain in the same report format. The Linux image installs [Noto Core](https://packages.debian.org/bookworm/fonts-noto-core) and [WenQuanYi Micro Hei](https://packages.debian.org/bookworm/fonts-wqy-microhei). The local Windows run uses the installed system fonts.

Windows rendered a mixed Latin, Devanagari, Chinese and Korean title. The Linux fixture verified the installed glyphs for Devanagari, Chinese, Japanese and Korean and passed four concurrent vector exports with networking disabled. The report regression confirmed shaping and embedded fonts. The offline operator smoke passed the existing PDF and JSON download flow.
