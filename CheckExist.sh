#!/usr/bin/env bash
set -euo pipefail

mkdir -p Check

# Models altındaki tüm klasörler
for dir in ./Models/*; do
    [[ -d "$dir" ]] || continue

    prefix="$(basename "$dir")_p"

    echo "=============================="
    echo "Klasör       : $dir"
    echo "Prefix       : $prefix"
    echo

    # Hem resim hem video dosyalarını tara
    files=$(find "$dir" -maxdepth 1 -type f \( \
        -name "${prefix}*.jpg"  -o \
        -name "${prefix}*.jpeg" -o \
        -name "${prefix}*.mp4" \
    \))

    if [[ -z "$files" ]]; then
        echo "HATA: ${prefix}*.jpg / *.jpeg / *.mp4 formatında dosya bulunamadı"
        continue
    fi

    nums=$(echo "$files" \
        | sed -E "s#.*/${prefix}([0-9]+).*#\1#" \
        | sort -n | uniq)

    if [[ -z "$nums" ]]; then
        echo "HATA: Dosya isimlerinden numara çıkarılamadı."
        continue
    fi

    outfile="Check/$(basename "$dir").txt"

    echo "$nums" | awk '
    NR==1{
        for(i=1;i<$1;i++) print i
        prev=$1
        next
    }
    {
        for(i=prev+1;i<$1;i++) print i
        prev=$1
    }' > "$outfile"

    echo "Eksik numaralar dosyası oluşturuldu: $outfile"

    if [[ ! -s "$outfile" ]]; then
        echo "Eksik numara bulunamadı."
    fi
done

echo
echo "Tüm klasörler işlendi."
