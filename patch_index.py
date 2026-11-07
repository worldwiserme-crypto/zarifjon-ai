"""
index.html ni avtomatik tuzatadi:  python patch_index.py index.html
Har bir o'zgarish tekshiriladi; topilmasa aniq xabar beradi.
"""
import sys, re

path = sys.argv[1] if len(sys.argv) > 1 else "index.html"
s = open(path, encoding="utf-8").read()
done = []

def replace_once(old, new, name):
    global s
    if new in s:
        done.append(f"allaqachon qo'llangan: {name}"); return
    assert s.count(old) == 1, f"TOPILMADI yoki bir nechta: {name}"
    s = s.replace(old, new); done.append(f"OK: {name}")

# 1) Rasm: brauzerda 600x800 JPEG ga siqish (5 MB base64 serverga 413 xatosini berardi)
start = s.find('document.getElementById("f_photo").onchange=')
end_marker = 'r.readAsDataURL(f);};'
end = s.find(end_marker, start)
if "cv.toDataURL" not in s:
    assert start != -1 and end != -1, "TOPILMADI: rasm handler"
NEW_PHOTO = r'''document.getElementById("f_photo").onchange=function(e){
  var f=e.target.files[0];if(!f)return;
  if(f.size>MAX_PHOTO){toast("Rasm 5MB dan katta bo'lmasligi kerak","err");e.target.value="";return;}
  var url=URL.createObjectURL(f),img=new Image();
  img.onload=function(){
    var tw=600,th=800,cv=document.createElement("canvas");cv.width=tw;cv.height=th;
    var cx=cv.getContext("2d");cx.fillStyle="#fff";cx.fillRect(0,0,tw,th);
    var sw=img.width,sh=img.height,k=Math.max(tw/sw,th/sh),dw=sw*k,dh=sh*k;
    cx.drawImage(img,(tw-dw)/2,(th-dh)*0.2,dw,dh);
    photoBase64=cv.toDataURL("image/jpeg",0.88);URL.revokeObjectURL(url);
    var thumb=document.getElementById("pThumb");thumb.innerHTML='<img src="'+photoBase64+'">';thumb.classList.add("has");
  };
  img.onerror=function(){URL.revokeObjectURL(url);toast("Rasmni o'qib bo'lmadi. JPG yoki PNG tanlang","err");e.target.value="";};
  img.src=url;
};'''
if "cv.toDataURL" in s:
    done.append("allaqachon qo'llangan: rasm siqish")
else:
    s = s[:start] + NEW_PHOTO + s[end + len(end_marker):]; done.append("OK: rasm siqish")

# 2) Yuborishdan oldin mehnat faoliyatini qayta yig'ish
replace_once('var langs=getSelectedLangs();', 'collectWorks();var langs=getSelectedLangs();', "collectWorks() submitda")

# 3) Vafot etgan qarindosh: yil kiritilmasa ish joyi yo'qolib ketardi
replace_once('var formattedJob=isDead?(dyear?dyear+" yil vafot etgan"+(job?" ("+job+")":""):""):(job);',
             'var formattedJob=isDead?((dyear?dyear+" yil vafot etgan":"vafot etgan")+(job?" ("+job+")":"")):(job);',
             "vafot etgan qarindosh")

# 4) Joriy lavozim sanasi: "2020-h.v." o'rniga "2020 y. - h.v."
replace_once('job_year:lastWork?(lastWork.from+(lastWork.to?"-"+lastWork.to:"")):"",',
             'job_year:(lastWork&&lastWork.from)?(lastWork.to==="h.v."?lastWork.from+" y. - h.v.":(lastWork.to?lastWork.from+"-"+lastWork.to+" yy.":lastWork.from+" y.")):"",',
             "job_year formati")

# 5) Serverga ichki _order maydoni yuborilmasin
replace_once('relatives:rels\n', 'relatives:rels.map(function(r){delete r._order;return r;})\n', "_order ni olib tashlash")

# 6) Muvaffaqiyatdan keyin WebApp ni yopish
replace_once('try{sessionStorage.removeItem("obj_draft")}catch(e){}',
             'try{sessionStorage.removeItem("obj_draft")}catch(e){}try{setTimeout(function(){window.Telegram.WebApp.close()},1800)}catch(e){}',
             "WebApp ni yopish")

open(path, "w", encoding="utf-8").write(s)
print("\n".join(done))
