# Hardware sweep: 20t-31gb-rtx5070

- CPU: Intel(R) Core(TM) Ultra 7 265K (20 cores / 20 threads)
- RAM: 31 GB · GPU: NVIDIA GeForce RTX 5070 11 GB · Windows 11 · Python 3.12.10
- Glyphbridge commit: a03d883 · 2026-11-29 · 2 sentence(s) per language, OS reserve 2.0 GB

How to read it: `scripts/hardware_sweep.py` (module docstring). chrF is against FLORES-200 human references; higher is better.

| phase | RAM cap | threads | device / GPU layers | cap | load+first s | s / sentence | total s | peak RAM MB | peak VRAM MB | chrF mixed | chrF 1→many | detected | cards |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| ram | 4 GB | all | cpu | workingset | 2.8 | 21.46 | 882.6 | 2048 | – | 59.4 | 56.3 | 24/26 | gemma-q4, hymt2-q4, madlad-int8, opus |
| ram | 6 GB | all | cpu | workingset | 2.7 | 5.35 | 222.3 | 4096 | – | 59.8 | 56.3 | 24/26 | gemma-q4, hymt2-q4, madlad-int8, opus |
| ram | 8 GB | all | cpu | workingset | 2.8 | 5.15 | 214.0 | 5602 | – | 59.8 | 56.3 | 24/26 | gemma-q4, hymt2-q4, madlad-int8, opus |
| ram | 10 GB | all | cpu | workingset | 2.8 | 5.03 | 209.3 | 7288 | – | 59.8 | 56.3 | 24/26 | gemma-q4, hymt2-q4, madlad-int8, opus |
| ram | 12 GB | all | cpu | workingset | 2.8 | 4.97 | 206.7 | 7282 | – | 59.8 | 56.3 | 24/26 | gemma-q4, hymt2-q4, madlad-int8, opus |
| ram | 14 GB | all | cpu | workingset | 2.7 | 4.59 | 190.8 | 9879 | – | 59.8 | 56.4 | 24/26 | gemma-q4, hymt2-q4, madlad-int8, opus |
| ram | 16 GB | all | cpu | workingset | 2.7 | 3.54 | 147.8 | 11815 | – | 59.8 | 56.7 | 24/26 | gemma-q4, hymt2-q4, madlad-int8, opus |
| ram | 18 GB | all | cpu | workingset | 2.6 | 3.45 | 144.2 | 11728 | – | 59.8 | 56.7 | 24/26 | gemma-q4, hymt2-q4, madlad-int8, opus |
| ram | 20 GB | all | cpu | workingset | 2.6 | 3.44 | 143.8 | 11695 | – | 59.8 | 56.7 | 24/26 | gemma-q4, hymt2-q4, madlad-int8, opus |
| ram | 22 GB | all | cpu | workingset | 2.5 | 3.43 | 143.3 | 11839 | – | 59.8 | 56.7 | 24/26 | gemma-q4, hymt2-q4, madlad-int8, opus |
| ram | 24 GB | all | cpu | workingset | 2.6 | 3.44 | 143.6 | 11671 | – | 59.8 | 56.7 | 24/26 | gemma-q4, hymt2-q4, madlad-int8, opus |
| ram | 26 GB | all | cpu | workingset | 2.6 | 3.44 | 143.6 | 11614 | – | 59.8 | 56.7 | 24/26 | gemma-q4, hymt2-q4, madlad-int8, opus |
| ram | 28 GB | all | cpu | workingset | 2.5 | 3.44 | 143.8 | 11354 | – | 59.8 | 56.7 | 24/26 | gemma-q4, hymt2-q4, madlad-int8, opus |
| ram | 30 GB | all | cpu | workingset | 2.6 | 3.44 | 143.5 | 11590 | – | 59.8 | 56.7 | 24/26 | gemma-q4, hymt2-q4, madlad-int8, opus |
| threads | – | 1 | cpu | none | 4.3 | 8.39 | 348.4 | 11921 | – | 60.2 | 56.7 | 24/26 | gemma-q4, hymt2-q4, madlad-int8, opus |
| threads | – | 2 | cpu | none | 3.9 | 5.28 | 220.6 | 11684 | – | 60.2 | 56.7 | 24/26 | gemma-q4, hymt2-q4, madlad-int8, opus |
| threads | – | 4 | cpu | none | 2.6 | 3.84 | 160.2 | 11844 | – | 60.2 | 56.7 | 24/26 | gemma-q4, hymt2-q4, madlad-int8, opus |
| threads | – | 8 | cpu | none | 2.5 | 3.39 | 141.7 | 11573 | – | 60.2 | 56.7 | 24/26 | gemma-q4, hymt2-q4, madlad-int8, opus |
| threads | – | 16 | cpu | none | 2.3 | 3.32 | 138.5 | 11746 | – | 60.2 | 56.7 | 24/26 | gemma-q4, hymt2-q4, madlad-int8, opus |
| threads | – | 20 | cpu | none | 2.3 | 3.36 | 140.2 | 11544 | – | 60.2 | 56.7 | 24/26 | gemma-q4, hymt2-q4, madlad-int8, opus |
| ram-gpu | 4 GB | all | cuda | workingset | 2.3 | 2.89 | 121.0 | 2048 | – | 42.1 | 33.7 | 17/26 | gemma-q4, hymt2-q4, opus (13 errors) |
| ram-gpu | 6 GB | all | cuda | workingset | 2.1 | 2.69 | 112.5 | 4096 | – | 41.5 | 33.7 | 16/26 | gemma-q4, hymt2-q4, opus (14 errors) |
| ram-gpu | 8 GB | all | cuda | workingset | 2.1 | 2.34 | 98.2 | 4826 | – | 41.5 | 33.7 | 16/26 | gemma-q4, hymt2-q4, opus (14 errors) |
| ram-gpu | 10 GB | all | cuda | workingset | 2.1 | 2.2 | 92.4 | 5559 | – | 41.5 | 33.7 | 16/26 | gemma-q4, hymt2-q4, opus (14 errors) |
| ram-gpu | 12 GB | all | cuda | workingset | 2.1 | 2.2 | 92.4 | 5559 | – | 41.5 | 33.7 | 16/26 | gemma-q4, hymt2-q4, opus (14 errors) |
| ram-gpu | 14 GB | all | cuda | workingset | 2.1 | 2.06 | 86.6 | 7235 | – | 41.5 | 33.7 | 16/26 | gemma-q4, hymt2-q4, opus (14 errors) |
| ram-gpu | 16 GB | all | cuda | workingset | 2.0 | 1.14 | 48.7 | 8386 | – | 41.7 | 33.7 | 16/26 | gemma-q4, hymt2-q4, opus (14 errors) |
| ram-gpu | 18 GB | all | cuda | workingset | 2.1 | 1.14 | 48.9 | 8309 | – | 41.7 | 33.7 | 16/26 | gemma-q4, hymt2-q4, opus (14 errors) |
| ram-gpu | 20 GB | all | cuda | workingset | 2.1 | 1.14 | 49.0 | 8301 | – | 41.7 | 33.7 | 16/26 | gemma-q4, hymt2-q4, opus (14 errors) |
| ram-gpu | 22 GB | all | cuda | workingset | 2.1 | 1.15 | 49.3 | 8292 | – | 41.7 | 33.7 | 16/26 | gemma-q4, hymt2-q4, opus (14 errors) |
| ram-gpu | 24 GB | all | cuda | workingset | 2.1 | 1.15 | 49.3 | 8276 | – | 41.7 | 33.7 | 16/26 | gemma-q4, hymt2-q4, opus (14 errors) |
| ram-gpu | 26 GB | all | cuda | workingset | 2.1 | 1.15 | 49.3 | 8313 | – | 41.7 | 33.7 | 16/26 | gemma-q4, hymt2-q4, opus (14 errors) |
| ram-gpu | 28 GB | all | cuda | workingset | 2.1 | 1.15 | 49.1 | 8335 | – | 41.7 | 33.7 | 16/26 | gemma-q4, hymt2-q4, opus (14 errors) |
| ram-gpu | 30 GB | all | cuda | workingset | 2.1 | 1.15 | 49.5 | 8332 | – | 41.7 | 33.7 | 16/26 | gemma-q4, hymt2-q4, opus (14 errors) |
| gpu | – | all | cuda / 0 | none | 2.6 | 2.27 | 95.9 | 8696 | – | 41.7 | 33.2 | 16/26 | gemma-q4, hymt2-q4, opus (14 errors) |
| gpu | – | all | cuda / 8 | none | 2.6 | 1.91 | 80.8 | 8654 | – | 41.9 | 33.5 | 16/26 | gemma-q4, hymt2-q4, opus (14 errors) |
| gpu | – | all | cuda / 16 | none | 2.4 | 1.67 | 70.9 | 8547 | – | 41.8 | 33.6 | 16/26 | gemma-q4, hymt2-q4, opus (14 errors) |
| gpu | – | all | cuda / 24 | none | 2.2 | 1.44 | 61.3 | 8480 | – | 41.6 | 33.7 | 16/26 | gemma-q4, hymt2-q4, opus (14 errors) |
| gpu | – | all | cuda / -1 | none | 2.1 | 1.15 | 49.2 | 8316 | – | 41.7 | 33.7 | 16/26 | gemma-q4, hymt2-q4, opus (14 errors) |
