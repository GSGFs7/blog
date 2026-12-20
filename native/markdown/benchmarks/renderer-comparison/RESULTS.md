# Renderer comparison

Generated at `2026-12-20T06:32:38.628813+00:00`.  
Input: CommonMark `spec.txt` (204971 bytes).  
SHA-256: `b74aec17b162406c847fe0849aaee880c9bbba241e50e09ecb6664f13ce8a7a6`.  
Warmups: 20; iterations per repeat: 40; repeats: 9.  
Pinned CPUs: `4`.

| Engine                        |         Version | Best ms | Median ms | Worst ms | vs fastest | HTML bytes |
| ----------------------------- | --------------: | ------: | --------: | -------: | ---------: | ---------: |
| rust renderer in this project |       workspace |  35.839 |    36.675 |   36.955 |     31.09x |     658382 |
| markdown-it.js default        |          15.0.0 |   8.206 |     8.417 |   11.046 |      7.14x |     228449 |
| markdown-it-rs upstream       | 0.7.0 workspace |   1.175 |     1.180 |    1.190 |      1.00x |     228436 |
| cmark-gfm default             |   0.29.0.gfm.14 |   1.714 |     1.719 |    1.728 |      1.46x |     228459 |
