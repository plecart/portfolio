/*
 * Capture de l'aperçu d'une vidéo dans l'admin (#291, décisions 2 et 8) : dans une ligne de la
 * galerie, la vidéo choisie se lit dans la ligne avant l'envoi ; on la fait défiler jusqu'à
 * l'instant voulu, et l'image affichée devient l'original de la même ligne — l'aperçu de la vidéo,
 * que le worker traite comme toute image (ADR 0015).
 *
 * Seul le fichier local se lit, par une adresse `blob:` (journal de spec de #291, [V] (b)) : la
 * vidéo déjà stockée n'est pas relue — servie par l'hôte des médias, une autre origine, elle
 * teinterait le canvas. Changer l'aperçu d'une vidéo enregistrée demande de choisir à nouveau son
 * fichier.
 *
 * Chaque bloc `.video-capture` (`VideoCaptureInput`, `content/admin.py`) réunit l'entrée de la
 * vidéo, son lecteur, le bouton de capture et une zone d'état, et porte le message de la capture
 * (`data-captured`) et le nom du fichier capturé (`data-file-name`) : le script n'écrit aucun texte
 * en dur. Un écouteur par évènement, sur le document : une ligne ajoutée après le chargement — copie
 * de la ligne modèle, bloc compris — est couverte sans rien brancher. Les évènements du lecteur ne
 * remontent pas : leur écouteur les prend à la descente, avant leur cible (troisième argument).
 *
 * Le bouton ne capture qu'une image décodée : il s'active à la première, et ne fait rien quand le
 * lecteur n'a pas d'image à montrer. Une autre vidéo choisie, ou aucune, retire de la ligne l'image
 * capturée dans la précédente : elle n'en serait pas l'aperçu.
 */
"use strict";
{
    // L'image capturée : un JPEG, que l'original admet, à une qualité sans perte visible ; le
    // worker en tire ses variantes WebP.
    const CAPTURE_TYPE = "image/jpeg";
    const CAPTURE_QUALITY = 0.92;

    // Par lecteur, l'adresse `blob:` de la vidéo qu'il lit, libérée quand une autre la remplace ;
    // et les entrées d'original qui tiennent une image capturée, jusqu'à ce qu'on y choisisse un
    // fichier à la main.
    const sources = new WeakMap();
    const captured = new WeakSet();

    // L'entrée de l'original de la ligne du bloc.
    const originalOf = (block) =>
        block.closest("tr").querySelector('input[type="file"][name$="-original"]');

    // Un original choisi à la main remplace la capture : son annonce s'efface. Sinon, le lecteur
    // lit la vidéo choisie, ou se cache sans elle ; l'état et la capture précédente s'effacent.
    document.addEventListener("change", (event) => {
        if (captured.delete(event.target)) {
            const row = event.target.closest("tr");
            row.querySelector(".video-capture [role=status]").textContent = "";
            return;
        }
        const block = event.target.closest?.(".video-capture");
        if (!block || event.target.type !== "file") {
            return;
        }
        const video = block.querySelector("video");
        const button = block.querySelector("button");
        const original = originalOf(block);
        if (captured.delete(original)) {
            original.value = "";
        }
        block.querySelector("[role=status]").textContent = "";
        if (sources.has(video)) {
            URL.revokeObjectURL(sources.get(video));
        }
        button.disabled = true;
        const file = event.target.files[0];
        video.hidden = button.hidden = !file;
        if (file) {
            sources.set(video, URL.createObjectURL(file));
            video.src = sources.get(video);
        } else {
            sources.delete(video);
            video.removeAttribute("src");
            video.load();
        }
    });

    document.addEventListener(
        "loadeddata",
        (event) => {
            const block = event.target.closest?.(".video-capture");
            if (block) {
                block.querySelector("button").disabled = false;
            }
        },
        true,
    );

    // L'image affichée, à sa taille native, devient l'original de la ligne.
    document.addEventListener("click", (event) => {
        const block = event.target.closest?.(".video-capture button")?.closest(".video-capture");
        const video = block?.querySelector("video");
        if (!video || video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA) {
            return;
        }
        const canvas = document.createElement("canvas");
        canvas.width = video.videoWidth;
        canvas.height = video.videoHeight;
        canvas.getContext("2d").drawImage(video, 0, 0);
        canvas.toBlob(
            (blob) => {
                if (!blob) {
                    return;
                }
                const files = new DataTransfer();
                files.items.add(new File([blob], block.dataset.fileName, { type: CAPTURE_TYPE }));
                const original = originalOf(block);
                original.files = files.files;
                captured.add(original);
                block.querySelector("[role=status]").textContent = block.dataset.captured;
            },
            CAPTURE_TYPE,
            CAPTURE_QUALITY,
        );
    });
}
