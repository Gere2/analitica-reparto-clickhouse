# Delivery Atlas · 15-minute presentation

[View the illustrated slides on GitHub](02-Presentacion.pdf) · [Interactive slides](https://delivery-atlas-demo.vercel.app/presentacion) · [Practise on a phone](https://delivery-atlas-demo.vercel.app/ensayo) · [Download the full team PDF](Delivery-Atlas-15-min.pdf)

Download the two smaller files before travelling. [Slides](02-Presentacion.pdf) contains all 12 slides. [Script and 20 practice questions](03-Guion-EN.pdf) contains the timed English script on pages 1–3, the operator cues on page 4 and five questions with answers for each speaker on pages 5–8. Questions are outside the 15-minute talk.

| Speaker | Slides | Script pages | Practice |
| --- | --- | --- | --- |
| Yago | 1, 4, 5, 12 | 1–3 | [Page 5 · Batches and throughput](https://delivery-atlas-demo.vercel.app/ensayo#qa-Yago) |
| Anuar | 2, 3, 10 | 1, 3 | [Page 6 · Architecture and test design](https://delivery-atlas-demo.vercel.app/ensayo#qa-Anuar) |
| Geremi | 6, first part of 7, 9 | 2–3 | [Page 7 · GPS and scale](https://delivery-atlas-demo.vercel.app/ensayo#qa-Geremi) |
| Juanro | Second part of 7, 8, 11 | 2–3 | [Page 8 · Uniqueness and database choice](https://delivery-atlas-demo.vercel.app/ensayo#qa-Juanro) |

## Rehearse the handoff

At 4:50, [follow the GPS update](https://delivery-atlas-demo.vercel.app/ensayo#slide-6) and repeat it with the same ID. At 6:35, [explain the map](https://delivery-atlas-demo.vercel.app/ensayo#slide-7). At 7:00, open the fleet. At 7:12, choose **Find our event**. Leave the SQL result for Juanro at 7:30. The image on slide 7 is from a separate session with different IDs.

At 9:30, [explain the hybrid architecture](https://delivery-atlas-demo.vercel.app/ensayo#slide-9). The optional live sample contains 50,000 events. The [200-million-event PC run](Fuentes/benchmarks/200M-PC-v2/resultado.json) was measured earlier. All rows were visible at 49:20. The [exact audit](Fuentes/benchmarks/200M-PC-v2/exact.json) finished at 55:52 from the same start, with 200 million distinct IDs. Both figures are elapsed times.

## Verification on 16 December

The [illustrated demo checks](Fuentes/Verificacion-16-dic/Illustrated-demo.json) show the GPS counter rising from 5,002 to 50,002 positions. The retried ID occurs once. Two separate 50,000-event hybrid samples reached full visibility in 5.781 s and 4.749 s. Both had 50,000 distinct IDs and 2,000 delivered orders.

[![Overview of all twelve illustrated slides](Slides-preview.jpg)](02-Presentacion.pdf)


The [automated rehearsal](Fuentes/Verificacion-16-dic/Ensayo-13m45s.json) exercised the controls on a 13:45 schedule with 1:15 to spare. The schedule does not measure human speaking pace.

| Test | Result |
| --- | --- |
| [GPS lookup across three sessions](Fuentes/Verificacion-16-dic/GPS-verificado.json) | 50,002 positions, 50,002 IDs and 501 couriers per session. Each target appeared once. |
| [Fresh installation](Fuentes/Verificacion-16-dic/Prueba-paquete.json) | HTTP 202 on send, HTTP 200 on retry, zero new events on retry. |
| [Hybrid sample](Fuentes/Verificacion-16-dic/Hibrida-50000.json) | 50,000 distinct IDs and 2,000 delivered orders in 3.646 s. |
| [Hybrid sample after restart](Fuentes/Verificacion-16-dic/Hibrida-50000-reinicio.json) | 50,000 distinct IDs and 2,000 delivered orders in 4.106 s. |

[Local demo instructions](../../docs/PRESENTATION.md) · [Full English script](Fuentes/presentaciones/final/SCRIPT-EN.md) · [GPS lookup screenshot](Fuentes/Verificacion-16-dic/timed-gps.png) · [Hybrid sample screenshot](Fuentes/Verificacion-16-dic/timed-scale.png)
