import edu.mit.csail.sdg.alloy4.Err;
import edu.mit.csail.sdg.alloy4.ErrorFatal;
import edu.mit.csail.sdg.ast.*;
import edu.mit.csail.sdg.parser.Macro;

import java.util.ArrayList;
import java.util.List;

/**
 * Serializes an Alloy expression into a string that is faithful to its
 * structure, without applying any normalization: two expressions get the same
 * string only if they are the same tree up to the renaming of bound variables.
 *
 * Bound variables (quantifiers, let) are printed as de Bruijn distances to the
 * innermost binder with the same label, so alpha-renaming keeps the string,
 * while shadowing and the choice of binder change it. Free variables are
 * printed with their label. Declarations with several names ("a, b: E") are
 * split into one binder per name, with E evaluated before any of the names is
 * bound. Operators are printed with their enum name.
 *
 * Pair with {@link ExprCanonicalizer} to get a key that is also insensitive to
 * commutativity, associativity and similar rewrites.
 */
public class ExprSerializer extends VisitReturn<String> {

    // null entries are placeholders that never match a variable
    private final List<String> binders = new ArrayList<>();

    public static String serialize(Expr expr) throws Err {
        return new ExprSerializer().visitThis(expr);
    }

    /** Puts a single variable in scope; undo with {@link #unbind}. */
    public void bind(String label) {
        binders.add(label);
    }

    /**
     * Puts the names of a declaration in scope, as the serializer does when it
     * visits a quantifier. Returns the number of binders added, to give to
     * {@link #unbind}.
     */
    public int bind(Decl d) {
        int k = d.names.size();
        if (d.disjoint != null || d.disjoint2 != null) {
            for (ExprHasName n : d.names)
                binders.add(n.label);
        } else {
            for (int i = 0; i < k; i++)
                binders.add(null);
            for (int i = 0; i < k; i++)
                binders.set(binders.size() - k + i, d.names.get(i).label);
        }
        return k;
    }

    public void unbind(int count) {
        for (int i = 0; i < count; i++)
            binders.remove(binders.size() - 1);
    }

    @Override
    public String visit(ExprBinary x) throws Err {
        return "(bin " + x.op.name() + " " + visitThis(x.left) + " " + visitThis(x.right) + ")";
    }

    @Override
    public String visit(ExprList x) throws Err {
        StringBuilder sb = new StringBuilder("(list " + x.op.name());
        for (Expr e : x.args)
            sb.append(' ').append(visitThis(e));
        return sb.append(")").toString();
    }

    @Override
    public String visit(ExprCall x) throws Err {
        StringBuilder sb = new StringBuilder("(call " + x.fun.label);
        for (Expr e : x.args)
            sb.append(' ').append(visitThis(e));
        return sb.append(")").toString();
    }

    @Override
    public String visit(ExprConstant x) throws Err {
        switch (x.op) {
            case NUMBER :
                return "(const NUMBER " + x.num + ")";
            case STRING :
                return "(const STRING " + x.string + ")";
            default :
                return "(const " + x.op.name() + ")";
        }
    }

    @Override
    public String visit(ExprITE x) throws Err {
        return "(ite " + visitThis(x.cond) + " " + visitThis(x.left) + " " + visitThis(x.right) + ")";
    }

    @Override
    public String visit(ExprLet x) throws Err {
        String bound = visitThis(x.expr);
        bind(x.var.label);
        String body = visitThis(x.sub);
        unbind(1);
        return "(let " + bound + " " + body + ")";
    }

    @Override
    public String visit(ExprQt x) throws Err {
        StringBuilder sb = new StringBuilder("(qt " + x.op.name());
        int pushed = 0;
        for (Decl d : x.decls) {
            int k = d.names.size();
            if (d.disjoint != null || d.disjoint2 != null) {
                sb.append(" (disj").append(d.disjoint2 != null ? "2 " : " ").append(k).append(" ").append(visitThis(d.expr)).append(")");
            } else {
                // "a, b: E" is "a: E, b: E" with E shifted past the names before it, without capturing them
                String bound = visitThis(d.expr);
                sb.append(" (bind ").append(bound).append(")");
                for (int i = 1; i < k; i++) {
                    binders.add(null);
                    pushed++;
                    sb.append(" (bind ").append(visitThis(d.expr)).append(")");
                }
                unbind(k - 1);
                pushed -= k - 1;
            }
            pushed += bind(d);
        }
        sb.append(" ").append(visitThis(x.sub)).append(")");
        unbind(pushed);
        return sb.toString();
    }

    @Override
    public String visit(ExprUnary x) throws Err {
        return "(un " + x.op.name() + " " + visitThis(x.sub) + ")";
    }

    @Override
    public String visit(ExprVar x) throws Err {
        for (int i = binders.size() - 1; i >= 0; i--)
            if (x.label.equals(binders.get(i)))
                return "(var " + (binders.size() - 1 - i) + ")";
        return "(free " + x.label + ")";
    }

    @Override
    public String visit(Sig x) throws Err {
        return "(sig " + x.label + ")";
    }

    @Override
    public String visit(Sig.Field x) throws Err {
        return "(field " + x.sig.label + " " + x.label + ")";
    }

    @Override
    public String visit(Func x) throws Err {
        throw new ErrorFatal("Func is not an expression");
    }

    @Override
    public String visit(Assert x) throws Err {
        throw new ErrorFatal("Assert is not an expression");
    }

    @Override
    public String visit(Macro x) throws Err {
        throw new ErrorFatal("Unexpanded macro " + x.getClass().getSimpleName());
    }
}
