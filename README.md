# Monitor Remote Control

Este es un sistema simple para controlar tu monitor ASUS VG279Q1A desde cualquier dispositivo en tu red local (como tu celular).

## Requisitos
- **ddcutil**: Ya está instalado y configurado en tu sistema Arch Linux.
- **Python 3**: Ya está instalado.

## Cómo usarlo
1. Navega a esta carpeta: `cd /home/zezenta/Desktop/Coding/proof-of-concepts/monitor-remote/`
2. Ejecuta el servidor: `./run.sh`
3. El servidor te mostrará una dirección IP (algo como `http://192.168.0.105:8088`).
4. Abre esa dirección en el navegador de tu celular.

## Controles
- **Brightness**: Ajusta el brillo del monitor.
- **Volume**: Ajusta el volumen de los altavoces del monitor.
- **Contrast**: Ajusta el contraste.

*Nota: Los cambios pueden tardar un segundo en aplicarse ya que el protocolo DDC/CI es un poco lento.*
