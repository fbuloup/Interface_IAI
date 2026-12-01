'<ADbasic Header, Headerversion 001.001>
'Process_Number                   = 2
'Initial_Processdelay             = 1500
'Eventsource                      = Timer
'Control_long_Delays_for_Stop     = No
'Priority                         = High
'Version                          = 1
'ADbasic_Version                  = 5.0.2
'Optimize                         = Yes
'Optimize_Level                   = 1
'<Header End>
' Real-time x4 decoding of a linear incremental encoder (signals A and B).
' Every rising and falling edge of A and B is counted:
'   q = 2*A + (A xor B) gives the binary state 0..3,
'   d = (q - q_old) and 3 : 1 -> +1 count, 3 -> -1 count, 2 -> error (missed edge)
#INCLUDE ADwinGoldII.INC

#DEFINE FS            24000       ' polling frequency (Hz), see FS >= 2 * v_max / 10 um = 2*100*1000/10 = 20kHz
#DEFINE BIT_A         1           ' digital input of A (1 = first DIO, as in DOCoMETRe)
#DEFINE BIT_B         2           ' digital input of B
#DEFINE UM_PER_COUNT  10.0        ' Unit Travel Distance (um per x4 count)

#DEFINE Count         Par_71      ' position in counts (PC side: Get_Par(71))
#DEFINE Errors        Par_72      ' number of impossible transitions (d = 2)
#DEFINE Position_mm   FPar_71     ' position in mm (PC side: Get_FPar(71))

DIM digin, a, b, q, q_old, d, cnt AS LONG

INIT:
  GLOBALDELAY = 3*10^8/FS         ' T11 timer tick = 10/3 ns
  digin = DIGIN_LONG()
  a = SHIFT_RIGHT(digin, BIT_A - 1) AND 1
  b = SHIFT_RIGHT(digin, BIT_B - 1) AND 1
  q_old = SHIFT_LEFT(a, 1) OR (a XOR b)
  cnt = 0
  Count = 0
  Errors = 0
  Position_mm = 0

EVENT:
  ' Read A and B at the same instant (one single read of all inputs)
  digin = DIGIN_LONG()
  a = SHIFT_RIGHT(digin, BIT_A - 1) AND 1
  b = SHIFT_RIGHT(digin, BIT_B - 1) AND 1

  ' Gray -> binary state, then modulo-4 difference
  q = SHIFT_LEFT(a, 1) OR (a XOR b)
  d = (q - q_old) AND 3
  q_old = q

  IF (d = 1) THEN INC(cnt)
  IF (d = 3) THEN DEC(cnt)
  IF (d = 2) THEN INC(Errors)     ' sampling too slow or noise: direction unknown

  Count = cnt
  Position_mm = cnt * UM_PER_COUNT / 1000