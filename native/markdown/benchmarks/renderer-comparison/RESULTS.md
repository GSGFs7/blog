# Renderer comparison

Generated at `2026-12-07T11:41:52.355172+00:00`.  
Input: CommonMark `spec.txt` (204971 bytes).  
SHA-256: `b74aec17b162406c847fe0849aaee880c9bbba241e50e09ecb6664f13ce8a7a6`.  
Warmups: 20; iterations per repeat: 40; repeats: 9.  
Pinned CPUs: `4`.

| Engine                        |         Version | Best ms | Median ms | Worst ms | vs fastest | HTML bytes |
| ----------------------------- | --------------: | ------: | --------: | -------: | ---------: | ---------: |
| rust renderer in this project |       workspace |  39.617 |    39.935 |   40.190 |     27.68x |     658382 |
| markdown-it.js default        |          15.0.0 |   8.356 |     9.622 |   12.229 |      6.67x |     228449 |
| markdown-it-rs upstream       | 0.7.0 workspace |   1.439 |     1.443 |    1.484 |      1.00x |     228436 |
| cmark-gfm default             |   0.29.0.gfm.14 |   1.747 |     1.764 |    1.775 |      1.22x |     228459 |
