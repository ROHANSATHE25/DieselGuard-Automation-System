# Business Data Contract — DieselGuard

- **Timezone**: `Asia/Kolkata` (frozen at run start).
- **Protected Gate OUT**: `17.12043914472357, 77.12578792282171` (directional radius 40m, outer 120m, departure confirm 300m).
- **Protected Gate IN**: `17.12036939427473, 77.12637766577495` (directional radius 40m, outer 120m, delivery min distance 5000m).
- **Approved Fleet**: Dynamically loaded from `reference/TRACKING DIESEL.xlsx` (`DISEL TRACKING` sheet, currently 58 vehicles).
- **Excel Output**: `Desktop\DieselGuard OUTPUT\TRACKING DIESEL.xlsx` (Columns F=FROM, G=TO, H=TIME [h]:mm, I=TOTAL TRIP KM, J=TOTAL DISEL).
- **No Fabricated Values**: Missing diesel is classified `INCOMPLETE_FUEL_EVIDENCE` and never written as `0`.
