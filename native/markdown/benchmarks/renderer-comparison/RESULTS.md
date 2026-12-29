# Renderer comparison

Generated at `2026-12-29T14:54:04.617289+00:00`.  
Input: CommonMark `spec.txt` (204971 bytes).  
SHA-256: `b74aec17b162406c847fe0849aaee880c9bbba241e50e09ecb6664f13ce8a7a6`.  
Warmups: 20; iterations per repeat: 40; repeats: 9.  
Pinned CPUs: `4`.

| Engine                        |         Version | Best ms | Median ms | Worst ms | vs fastest | HTML bytes |
| ----------------------------- | --------------: | ------: | --------: | -------: | ---------: | ---------: |
| rust renderer in this project |       workspace |  12.788 |    12.978 |   13.272 |     10.98x |     252881 |
| markdown-it.js default        |          15.0.0 |   8.241 |     8.362 |   11.288 |      7.08x |     228449 |
| markdown-it-rs upstream       | 0.7.0 workspace |   1.177 |     1.182 |    1.188 |      1.00x |     228436 |
| cmark-gfm default             |   0.29.0.gfm.14 |   1.720 |     1.731 |    1.749 |      1.46x |     228459 |
