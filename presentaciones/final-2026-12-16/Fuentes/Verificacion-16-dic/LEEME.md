# Comprobaciones del 16 de diciembre

Las coordenadas, los pedidos y los clics son sintéticos. Los recuentos se leyeron en ClickHouse. Cada ejecución tiene su propio identificador.

- **GPS-verificado.json** reúne tres consultas independientes. Cada sesión acabó con 50.002 posiciones, 50.002 IDs, 501 repartidores y una fila para el evento buscado. Los dos eventos iniciales son la posición de partida y la actualización. El reintento no añade otra fila.
- **Ensayo-13m45s.json** registra el recorrido de teclado automatizado en WebKit. A las 7:12 se inició la búsqueda con 15.002 posiciones. A las 7:30 había 50.002. Los 13:45 corresponden a las señales y transiciones programadas, pendientes de ensayo oral con todo el equipo.
- **Hibrida-50000.json** y **Hibrida-50000-reinicio.json** recogen dos cargas diferentes. La primera verificación terminó en 3,646 segundos y la segunda en 4,106. Cada una incluye 10.000 estados enviados por la API, 10.000 clics y 30.000 posiciones enviados directamente a Kafka. ClickHouse verificó 2.000 pedidos entregados y 50.000 IDs únicos.
- **Prueba-paquete.json** recoge el envío, el reintento y el mapa en una instalación limpia con los archivos de Demo-Mac.
- Los dos PNG son capturas del ensayo automático. La demo utiliza el servidor local del Mac.

La medición histórica de 200 millones de eventos está en ../benchmarks/200M-PC-v2. Su ejecución es independiente de las muestras anteriores.
