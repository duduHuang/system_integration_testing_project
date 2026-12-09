import serial,time

ser=serial.Serial('/dev/ttyACM0',9600)
flag=ser.is_open

if flag:
  while True:
    ser.write(b"123456789\n")
    time.sleep(0.01)