# Hardware sweep: 20t-31gb-rtx5070

- CPU: Intel(R) Core(TM) Ultra 7 265K (20 cores / 20 threads)
- RAM: 31 GB · GPU: NVIDIA GeForce RTX 5070 11 GB · Windows 11 · Python 3.14.7
- Glyphbridge commit: 8fc945c · 2026-11-28 · 2 sentence(s) per language, OS reserve 2.0 GB

How to read it: `scripts/hardware_sweep.py` (module docstring). chrF is against FLORES-200 human references; higher is better.

| phase | RAM cap | threads | device / GPU layers | cap | load+first s | s / sentence | total s | peak RAM MB | peak VRAM MB | chrF mixed | chrF 1→many | detected | cards |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| ram | 4 GB | all | cpu | workingset | 11.8 | 4.61 | 200.6 | 2048 | – | 61.2 | 60.7 | 24/26 | madlad-int8, opus |
| ram | 6 GB | all | cpu | workingset | 9.0 | 3.3 | 144.2 | 4096 | – | 61.2 | 60.7 | 24/26 | madlad-int8, opus |
| ram | 8 GB | all | cpu | workingset | 8.3 | 3.18 | 138.9 | 5233 | – | 61.2 | 60.7 | 24/26 | madlad-int8, opus |
| ram | 10 GB | all | cpu | workingset | 8.6 | 3.12 | 136.6 | 4695 | – | 61.2 | 60.7 | 24/26 | madlad-int8, opus |
| ram | 12 GB | all | cpu | workingset | 8.6 | 3.13 | 137.1 | 5053 | – | 61.2 | 60.7 | 24/26 | madlad-int8, opus |
| ram | 14 GB | all | cpu | workingset | 8.7 | 3.02 | 132.4 | 4834 | – | 61.2 | 60.7 | 24/26 | madlad-int8, opus |
| ram | 16 GB | all | cpu | workingset | 8.4 | 3.07 | 134.2 | 5110 | – | 61.2 | 60.7 | 24/26 | madlad-int8, opus |
| ram | 18 GB | all | cpu | workingset | 8.7 | 2.97 | 130.6 | 5044 | – | 61.2 | 60.7 | 24/26 | madlad-int8, opus |
| ram | 20 GB | all | cpu | workingset | 8.3 | 2.89 | 126.7 | 4893 | – | 61.2 | 60.7 | 24/26 | madlad-int8, opus |
| ram | 22 GB | all | cpu | workingset | 8.4 | 2.88 | 126.6 | 4932 | – | 61.2 | 60.7 | 24/26 | madlad-int8, opus |
| ram | 24 GB | all | cpu | workingset | 8.5 | 2.98 | 130.6 | 4698 | – | 61.2 | 60.7 | 24/26 | madlad-int8, opus |
| ram | 26 GB | all | cpu | workingset | 8.8 | 3.17 | 138.8 | 4728 | – | 61.2 | 60.7 | 24/26 | madlad-int8, opus |
| ram | 28 GB | all | cpu | workingset | 8.6 | 3.2 | 139.8 | 4740 | – | 61.2 | 60.7 | 24/26 | madlad-int8, opus |
| ram | 30 GB | all | cpu | workingset | 8.8 | 3.16 | 138.3 | 5061 | – | 61.2 | 60.7 | 24/26 | madlad-int8, opus |
| threads | – | 1 | cpu | none | 14.3 | 7.25 | 311.6 | 5121 | – | 61.6 | 60.7 | 24/26 | madlad-int8, opus |
| threads | – | 2 | cpu | none | 15.4 | 7.01 | 302.9 | 5424 | – | 61.6 | 60.7 | 24/26 | madlad-int8, opus |
| threads | – | 4 | cpu | none | 14.3 | 5.78 | 251.2 | 5413 | – | 61.6 | 60.7 | 24/26 | madlad-int8, opus |
| threads | – | 8 | cpu | none | 13.3 | 4.81 | 210.7 | 5122 | – | 61.6 | 60.7 | 24/26 | madlad-int8, opus |
| threads | – | 16 | cpu | none | 10.4 | 4.02 | 175.2 | 5045 | – | 61.6 | 60.7 | 24/26 | madlad-int8, opus |
| threads | – | 20 | cpu | none | 12.6 | 4.5 | 197.2 | 5265 | – | 61.5 | 60.7 | 24/26 | madlad-int8, opus |
