# Launch monitor methods and what this rig can do (researched 2026-11-28)

Rig: Pi 5, TI IWR6843LEVM (60 GHz FMCW, raw range-bin dump over the CP2105 UART at
1,041,667 baud: 16 frames x 3 ms, 53 bins, 244 KB, 2.4 s), OmniPreSense OPS243-A
(24 GHz CW, 4096-sample rolling buffer at 30 ksps), OV9281 mono global shutter
(640x400 at ~240 fps), behind the ball. "(inf.)" marks arithmetic or inference
rather than a sourced figure.

## Hardware limits

- UART: the IWR6843 goes to 3,125,000 baud [1]; users report lost bits at
  1,843,200 and above [2]. The LEVM's CP2105 caps it: Enhanced port 2.0 Mbaud,
  Standard 921,600 [3].
- LEVM antenna: FOV 120 x 80 deg; resolution 15 deg on the 8-element axis, 58 deg
  on the other [4]. Upstream measured 0.86 deg MAE vs TrackMan on the long axis [5].
- Chirp: v_unamb = lambda / (4 Tc); minimum idle 2-7 us [6]; IF 10 MHz, 12.5 Msps [7].
- OPS243-A: 30 ksps gives 93.2 m/s max; 4096 samples = 136.5 ms; pre-trigger split
  S#0-32; hardware trigger on J3 pin 3 [8].
- OV9281: 1280x800 at 120 fps [9]. Pi driver: row time 9.1 us, minimum exposure one
  row, 22 blank rows minimum, so 640x400 is about 260 fps (10-bit) / 325 fps (8-bit)
  and the rate depends on rows only (about 620 fps at 200 rows, inf.). trigger-mode
  gives one frame per pulse; no strobe control in rpi-6.12 [10][11].

## Ranked recommendations

| # | Do | Gain | Effort / risk | Needs |
|---|---|---|---|---|
| 1 | Firmware finds the ball's peak bin per frame and sends +-4 bins (9 of 53) | 244 KB -> ~41 KB; readout 2.4 s -> ~0.4 s (inf.) | Medium; a wrong peak loses the shot, keep the full dump as fallback | Firmware [12] |
| 2 | Raise the dump baud to 2,000,000 (CP2105 Enhanced ceiling) | Alone 1.2 s, with #1 ~0.2 s (inf.) | Low; test for bit loss with a CRC first | Firmware [1][2][3] |
| 3 | Use the range-walk speed only to pick the Doppler alias, then take phase Doppler | Speed noise ~0.1-0.2 m/s; steadier angles | Medium | Software [6][13] |
| 4 | Club speed from the OPS243 buffer on the camera's trigger | Club speed and smash factor | Low | Built: `--ops243-club-speed` [8][14] |
| 5 | Club path / attack angle from IWR phase on the club in the 3-4 frames before impact, cross-checked by the camera | New metrics, +-2 deg class | High; experimental upstream | Software [5][15] |
| 6 | Spin axis from face-to-path over spin loft, face = (launch dir - (1-k) path) / k, k = 0.85 driver / 0.75 irons | Shots curve | Low after #5; clamp, a noisy path curves the wrong way | Software [16][17] |
| 7 | Measured spin: metal dot or Titleist RCT ball + the OPS243 buffer (amplitude flashes at the spin rate) | Real total spin; irons and wedges first (a driver turns ~2.7 times in 4.6 m, inf.) | Medium | Dots ~$15 or RCT balls ~$55/dozen [18][19][20] |
| 8 | IR strobe off the camera's STROBE pad, exposure 1000 -> 50-100 us | Club blur 40 mm -> 2-4 mm | Medium; sensor register writes | 850 nm LEDs + MOSFET ~$25 [10][11] |
| 9 | Second OV9281 with a 16 mm lens and marked balls | Camera-measured spin and axis (ball ~147 px) | High | ~$50 plus #8 [21][22] |
| 10 | A single-TX burst, ~1 GHz sweep, Tc ~12 us | +-100 m/s unambiguous Doppler (inf.) | High; firmware redesign | Firmware [6] |

## Not worth doing

- DCA1000 / LVDS (~$599, debug-only per TI) or SPI (60-pin connector only):
  cutting the payload does more [4][7][23].
- Camera external-trigger mode: one frame per pulse defeats free-running 240 fps [10].
- PiTrac-style multi-exposure from behind: the ball moves ~1/4 diameter per ms in
  the image, so the exposures overlap (inf.) [21].
- Dimple spin at 13-15 px, or ball speed from apparent size (~5% error, inf.).
- Unmarked-ball radar spin: the modulation is weak [18][14].
- Horizontal launch from the radar's 58-deg axis: keep the camera [4].

## Fusion

Rapsodo: radar detects and triggers, the camera gives angles and the range
anchor, radar gives radial speed [15]. Full Swing: 24 GHz CW + FMCW buffered
continuously and processed after a trigger [24]. Here: impact is the common time
zero; the OPS243 gives two timestamps (buffer start, trigger) [8].

## Sources

1. https://e2e.ti.com/support/sensors-group/sensors/f/sensors-forum/989233/iwr6843isk-ods-how-to-configure-uart-s-baud-rate-to-1843000-3125000-on-iwr6843-es2-0
2. https://e2e.ti.com/support/sensors-group/sensors/f/sensors-forum/995712/iwr6843isk-ods-iwr6843-lost-data-bit-when-uart-baudrate-is-1843200-or-higher
3. https://learn.adafruit.com/adafruit-cp2105-friend-usb-to-dual-uart-serial-converters/overview
4. https://www.ti.com/lit/pdf/swru585
5. https://github.com/open-flight/openflight/blob/main/docs/iwr6843/index.md
6. https://www.ti.com/lit/pdf/swra553
7. https://www.ti.com/lit/pdf/SWRS219
8. https://omnipresense.com/wp-content/uploads/2026/09/AN-027-C_Rolling-Buffer.pdf
9. https://www.ovt.com/wp-content/uploads/2024/05/OV9281-PB-v1.4-WEB.pdf
10. https://github.com/raspberrypi/linux/blob/rpi-6.12.y/drivers/media/i2c/ov9282.c
11. https://patchew.org/linux/20251209-ov9282-flash-strobe-v10-0-0117cab82e2d@linux.dev
12. https://dev.ti.com/tirex/content/mmwave_industrial_toolbox_4_11_0/labs/Out_Of_Box_Demo/docs/Out_Of_Box_Demo_User_Guide.html
13. https://www.ti.com/document-viewer/lit/html/TIDUF76/GUID-831C9BF1-2AB1-4A16-A7B5-7CBB0BCB211B
14. https://github.com/open-flight/openflight/blob/main/docs/how-it-works/rolling-buffer.md
15. https://patents.google.com/patent/US10754025
16. https://www.titleist.com/learning-lab/performance/golf-club-path
17. https://www.garmin.com/en-GB/blog/3-key-differences-between-garmin-approach-r50-and-r10
18. https://patents.google.com/patent/US8845442
19. https://flightscope.com/faqs/main
20. https://www.titleist.com/rct-trackman
21. https://github.com/PiTracLM/PiTrac/blob/main/Software/web-server/configurations.json
22. https://github.com/PiTracLM/PiTrac/blob/main/Software/LMSourceCode/ImageProcessing/ball_image_proc.cpp
23. https://www.ti.com/tool/DCA1000EVM
24. https://patents.google.com/patent/US11844990B2

Not confirmed: whether the IWR's baud divisor lands close enough to the CP2105's
2.0 Mbaud; the Pi 5 RP1 UART ceiling.
