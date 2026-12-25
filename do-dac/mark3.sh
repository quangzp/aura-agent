# args: img out scale
cd /tmp; S=$3
cc() { convert $1 -define connected-components:verbose=true -connected-components $2 null: | awk 'NR>1{split($2,a,/[x+]/);print a[1],a[2],a[3],a[4],($NF ~ /255/)}'; }
convert $1 -colorspace Gray -morphology EdgeOut Diamond:1 -threshold 6% e.png
convert e.png \( +clone -morphology Open Rectangle:45x1 \) \( e.png -morphology Open Rectangle:1x20 \) -delete 0 -compose Lighten -composite l.png
convert e.png l.png -compose MinusSrc -composite -threshold 50% -morphology Close Rectangle:9x1 t.png
{ cc e.png 4 | awk '!$5&&$1>=14&&$2>=12&&$1<=400&&$2<=60{print $1,$2,$3,$4}'; cc t.png 8 | awk '$5&&$1>=6&&$2>=5&&$1<=500&&$2<=60&&$1*$2>=50{print $1,$2,$3,$4}'; } |
 awk '{cx=$3+$1/2;cy=$4+$2/2;for(i=1;i<=n;i++)if((cx-X[i])^2<400&&(cy-Y[i])^2<81)next;n++;X[n]=cx;Y[n]=cy;print int(cy/12),$0}' | sort -k1n -k4n | cut -d' ' -f2- > b.txt
awk '{print NR,$3,$4,$1,$2}' b.txt
awk -v S=$S '{x=$3*S;y=$4*S;w=$1*S;h=$2*S;tw=length(NR)*9+3;tx=x-tw;if(tx<0)tx=0;printf "fill none stroke red stroke-width 1 rectangle %d,%d %d,%d\nstroke none fill red rectangle %d,%d %d,%d fill white font-size 15 text %d,%d \"%d\"\n",x,y,x+w,y+h,tx,y+h/2-8,tx+tw,y+h/2+8,tx+1,y+h/2+6,NR}' b.txt > d.txt
convert $1 -resize ${S}00% -draw "$(cat d.txt)" $2
